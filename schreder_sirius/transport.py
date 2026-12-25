"""
BLE transport for the Schréder/Sirius driver.

This is the only module that imports ``bleak`` and talks to a real radio. It
wraps the quirks recovered during reverse engineering:

  * A fresh pairing is often needed per connection; on Linux we drive
    ``bluetoothctl`` to remove+repair the device (BlueZ caches a stale bond
    otherwise).
  * After connecting, the driver accepts commands for only ~8 seconds (the
    "unauthenticated window"); long jobs must be resumed across reconnects.
  * CONFIG_READ answers arrive on the serial (0x5404) notify channel, while
    Configuration-Store blocks arrive on the OTA data (0x1014) channel.

``bleak`` is imported lazily so the pure-logic layers and the test-suite work
without Bluetooth installed.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time

from . import protocol as P


class TransportError(RuntimeError):
    pass


def _require_bleak():
    try:
        from bleak import BleakClient, BleakScanner  # noqa: F401
        from bleak.exc import BleakError  # noqa: F401
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise TransportError(
            "The 'bleak' package is required for radio operations.\n"
            "Install it with:  pip install bleak"
        ) from exc
    from bleak import BleakClient, BleakScanner
    from bleak.exc import BleakError

    return BleakClient, BleakScanner, BleakError


# ---------------------------------------------------------------------------
# bluetoothctl helpers (Linux / BlueZ)
# ---------------------------------------------------------------------------
def _btctl(commands: list[str], timeout: float = 15.0) -> str:
    script = "\n".join(commands) + "\nexit\n"
    try:
        r = subprocess.run(
            ["bluetoothctl"],
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return r.stdout + r.stderr
    except FileNotFoundError:
        return ""
    except subprocess.TimeoutExpired:
        return "(timeout)"


def remove_and_pair(address: str, verbose: bool = True) -> None:
    """Remove a cached bond and pair freshly (Linux only; no-op elsewhere)."""
    if not sys.platform.startswith("linux"):
        return
    if verbose:
        print(f"  [bt] remove {address}")
    _btctl([f"remove {address}"], timeout=8)
    time.sleep(1)
    if verbose:
        print("  [bt] scan + pair ...")
    _btctl(["agent NoInputNoOutput", "default-agent", "scan on"], timeout=5)
    time.sleep(3)
    _btctl(["agent NoInputNoOutput", "default-agent", f"pair {address}"], timeout=15)
    _btctl([f"trust {address}"], timeout=8)
    time.sleep(1)


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------
async def scan(timeout: float = 8.0) -> list[dict]:
    """Scan for BLE devices and flag likely Schréder/Sirius drivers.

    Matches the advertised beacon name 'SCHREDER BLE' plus related keywords
    (sirius / lgit / ota), which is how these luminaires expose themselves.
    """
    BleakClient, BleakScanner, _ = _require_bleak()
    devices = await BleakScanner.discover(timeout=timeout)
    out = []
    for d in devices:
        name = d.name or ""
        low = name.lower()
        is_target = any(k in low for k in ("schreder", "sirius", "lgit", "ota"))
        out.append(
            {
                "address": d.address,
                "name": name or "(no name)",
                "rssi": getattr(d, "rssi", None),
                "is_target": is_target,
            }
        )
    out.sort(key=lambda e: (not e["is_target"], -(e["rssi"] or -999)))
    return out


# ---------------------------------------------------------------------------
# Notification routing
# ---------------------------------------------------------------------------
class _Collector:
    """Collects raw notifications from one characteristic into a reassembler."""

    def __init__(self) -> None:
        self.reasm = P.FrameReassembler()
        self.raw: list[bytes] = []

    def handle(self, _sender, data: bytearray) -> None:
        b = bytes(data)
        self.raw.append(b)
        self.reasm.feed(b)


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------
class SiriusSession:
    """A single connected session to a driver (one ~8-second window).

    Use as an async context manager::

        async with SiriusSession(address) as s:
            frame = await s.request_serial(protocol.build_config_read(3, 0, 16))
    """

    def __init__(
        self,
        address: str,
        *,
        pair: bool = True,
        connect_timeout: float = 15.0,
        verbose: bool = True,
    ) -> None:
        self.address = address
        self.pair = pair
        self.connect_timeout = connect_timeout
        self.verbose = verbose
        self._client = None
        self._serial = _Collector()  # 0x5404 notifications
        self._ota = _Collector()     # 0x1014 notifications
        self._connected_at = 0.0

    # -- lifecycle ---------------------------------------------------------
    async def __aenter__(self) -> "SiriusSession":
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.disconnect()

    async def connect(self) -> None:
        BleakClient, _, BleakError = _require_bleak()
        if self.pair:
            remove_and_pair(self.address, verbose=self.verbose)
        client = BleakClient(self.address, timeout=self.connect_timeout)
        last_exc = None
        for attempt in range(3):
            try:
                await client.connect()
                for _ in range(50):
                    if client.is_connected:
                        break
                    await asyncio.sleep(0.1)
                if not client.is_connected:
                    raise TransportError("connected flag never set")
                self._client = client
                self._connected_at = time.monotonic()
                await asyncio.sleep(0.3)
                if self.verbose:
                    print("  [+] connected")
                await self._start_notifies()
                return
            except Exception as exc:  # noqa: BLE001 - retry any connect failure
                last_exc = exc
                if self.verbose:
                    print(f"  [!] connect attempt {attempt + 1}/3: {exc}")
                if attempt < 2:
                    await asyncio.sleep(2)
                    remove_and_pair(self.address, verbose=False)
        raise TransportError(f"failed to connect to {self.address}: {last_exc}")

    async def _start_notifies(self) -> None:
        for uuid, col in ((P.UUID_SERIAL, self._serial), (P.UUID_OTA_DATA, self._ota)):
            try:
                await self._client.start_notify(uuid, col.handle)
            except Exception as exc:  # noqa: BLE001
                if self.verbose:
                    print(f"  [!] notify {uuid}: {exc}")

    async def disconnect(self) -> None:
        try:
            if self._client and self._client.is_connected:
                await self._client.disconnect()
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._client = None

    # -- state -------------------------------------------------------------
    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    @property
    def window_remaining(self) -> float:
        """Seconds left in the ~8s unauthenticated window (best-effort)."""
        if not self._connected_at:
            return 0.0
        return max(0.0, 8.0 - (time.monotonic() - self._connected_at))

    # -- raw I/O -----------------------------------------------------------
    async def _write(self, uuid: str, payload: bytes) -> None:
        """Write, preferring with-response and falling back to without."""
        try:
            await self._client.write_gatt_char(uuid, payload, response=True)
        except Exception:  # noqa: BLE001
            await self._client.write_gatt_char(uuid, payload, response=False)

    async def read_char(self, uuid: str) -> bytes:
        return bytes(await self._client.read_gatt_char(uuid))

    async def request_serial(
        self, payload: bytes, *, expect_op: int | None = None, timeout: float = 5.0
    ) -> bytes | None:
        """Send a serial (0x5404) command and wait for the next matching frame."""
        before = len(self._serial.reasm.frames)
        await self._write(P.UUID_SERIAL, payload)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frames = self._serial.reasm.frames[before:]
            for fr in frames:
                if expect_op is None or (fr and fr[0] == expect_op):
                    return fr
            await asyncio.sleep(0.05)
        return None

    async def request_cs_block(
        self, payload: bytes, *, timeout: float = 2.0
    ) -> bytes | None:
        """Send a CS block request (0x1018) and collect the 0x1014 notify data."""
        self._ota.raw.clear()
        await self._write(P.UUID_OTA_CS_BLOCK, payload)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._ota.raw:
                await asyncio.sleep(0.2)  # let trailing fragments arrive
                return b"".join(self._ota.raw)
            await asyncio.sleep(0.05)
        return None
