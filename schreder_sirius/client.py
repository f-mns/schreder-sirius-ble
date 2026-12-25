"""
High-level control client for the Schréder "SCHREDER BLE" / Sirius driver.

This is the layer most users want: a small, task-oriented API that hides the
pairing dance and the ~8-second window, exposing the driver's functions as
simple method calls.

    from schreder_sirius import SiriusClient

    async def main():
        client = SiriusClient("AA:BB:CC:DD:EE:FF")
        print(await client.info())
        await client.dim(level=25)          # temporary
        banks = await client.read_banks([3, 4, 7])

Every destructive or persistent operation is gated behind an explicit
``confirm=True`` argument and is refused otherwise -- see the docstrings.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from . import decode, protocol
from .transport import SiriusSession, scan


@dataclass
class DeviceInfo:
    address: str
    ota_version: str | None = None
    product_code: str | None = None
    serial_number: str | None = None
    banks: dict[int, str] = field(default_factory=dict)


class SiriusClient:
    """Task-oriented control client. One instance targets one device address."""

    def __init__(
        self,
        address: str,
        *,
        pair: bool = True,
        verbose: bool = True,
    ) -> None:
        self.address = address
        self.pair = pair
        self.verbose = verbose

    def _session(self) -> SiriusSession:
        return SiriusSession(self.address, pair=self.pair, verbose=self.verbose)

    # -- discovery ---------------------------------------------------------
    @staticmethod
    async def scan(timeout: float = 8.0) -> list[dict]:
        """Scan for nearby drivers (advertised name 'SCHREDER BLE')."""
        return await scan(timeout=timeout)

    # -- authentication ----------------------------------------------------
    async def auth_test(self, key: str | None = None) -> dict:
        """Probe authentication behaviour.

        With no key, this documents the unauthenticated window: it simply reads
        a known bank without sending a key and reports whether the read
        succeeded. With a key, it sends the auth request and reports the status
        byte returned by the driver.
        """
        async with self._session() as s:
            if key is None:
                frame = await s.request_serial(
                    protocol.build_config_read(3, 0, 8),
                    expect_op=protocol.Op.CONFIG_READ_CFM,
                )
                ok = frame is not None and len(frame) > 2
                return {"authenticated": False, "read_without_key": ok}
            frame = await s.request_serial(
                protocol.build_security_key(key),
                expect_op=protocol.Op.SECURITY_KEY_CFM,
                timeout=6.0,
            )
            if frame is None:
                return {"authenticated": False, "status": None, "note": "timeout"}
            status = protocol.parse_security_cfm(frame)
            return {"authenticated": status == 0, "status": status}

    # -- reads -------------------------------------------------------------
    async def info(self) -> DeviceInfo:
        """Read identifying info: OTA version, product code, serial, bank map."""
        info = DeviceInfo(address=self.address)
        async with self._session() as s:
            try:
                ver = await s.read_char(protocol.UUID_OTA_VERSION)
                info.ota_version = protocol.hexstr(ver)
            except Exception:  # noqa: BLE001
                pass
            for bank in (3, 4, 7):
                frame = await s.request_serial(
                    protocol.build_config_read(bank, 0, 16),
                    expect_op=protocol.Op.CONFIG_READ_CFM,
                )
                if frame:
                    payload = protocol.parse_config_read(frame)
                    res = decode.decode_bank(bank, payload)
                    info.banks[bank] = res.text or res.hex
                    if bank == 3:
                        info.product_code = res.text
                    elif bank == 4:
                        info.serial_number = res.text
        return info

    async def read_banks(
        self,
        banks: list[int],
        *,
        start: int = 0,
        end: int = 255,
        chunk: int = 16,
        key: str | None = None,
    ) -> dict[int, bytes]:
        """Read one or more EEPROM/memory banks fully (read-only)."""
        result: dict[int, bytearray] = {b: bytearray() for b in banks}
        async with self._session() as s:
            if key:
                await s.request_serial(
                    protocol.build_security_key(key),
                    expect_op=protocol.Op.SECURITY_KEY_CFM,
                    timeout=6.0,
                )
            for bank in banks:
                addr = start
                while addr <= end and s.is_connected:
                    length = min(chunk, end - addr + 1)
                    frame = await s.request_serial(
                        protocol.build_config_read(bank, addr, length),
                        expect_op=protocol.Op.CONFIG_READ_CFM,
                    )
                    if frame is None:
                        break  # bank absent or window closed
                    payload = protocol.parse_config_read(frame)
                    result[bank].extend(payload)
                    if len(payload) < length:
                        break  # bank ended early
                    addr += length
        return {b: bytes(v) for b, v in result.items()}

    async def read_cs(self, max_words: int = 80, *, step: int = 10) -> bytes:
        """Read the Configuration Store via 0x1018/0x1014 (read-only)."""
        out = bytearray()
        async with self._session() as s:
            for offset in range(0, max_words, step):
                data = await s.request_cs_block(
                    protocol.build_cs_block_request(offset, step * 2)
                )
                if not data:
                    break
                out.extend(data)
        return bytes(out)

    # -- control (temporary) ----------------------------------------------
    async def dim(self, level: int) -> tuple[int, int] | None:
        """Set a *temporary* brightness level (0..255). Reverts on disconnect.

        This is non-persistent by design of the driver; to change the level
        permanently you must rewrite the Configuration Store (see
        :meth:`write_config`).
        """
        async with self._session() as s:
            frame = await s.request_serial(
                protocol.build_dimming(level),
                expect_op=protocol.Op.DIMMING_CFM,
                timeout=2.0,
            )
            return protocol.parse_dimming_cfm(frame) if frame else None

    # -- control (persistent, gated) --------------------------------------
    async def change_key(
        self, current_key: str, new_key: str, *, confirm: bool = False
    ) -> int | None:
        """Change the device access key. **Persistent.** Requires confirm=True.

        You must supply the currently valid key. Returns the driver status byte
        (0 == accepted) or None on timeout.
        """
        if not confirm:
            raise PermissionError(
                "change_key is persistent; pass confirm=True to proceed"
            )
        async with self._session() as s:
            frame = await s.request_serial(
                protocol.build_change_key(current_key, new_key),
                expect_op=protocol.Op.SECURITY_KEY_CFM,
                timeout=6.0,
            )
            return protocol.parse_security_cfm(frame) if frame else None

    async def write_cs_block(
        self, offset_words: int, data: bytes, *, confirm: bool = False
    ) -> bool:
        """Write one Configuration-Store block via 0x1018. **Persistent, EXPERIMENTAL.**

        This is the candidate path for persistent settings such as the dim fade
        time (see docs/MEMORY-MAP.md). Persistence of CS write-back was **not**
        confirmed during the original analysis -- the old proof-of-concept only
        ever sent the 4-byte read header and never the data payload -- so this
        method is provided for authorised bench testing only and is gated
        behind ``confirm=True``.

        The on-wire frame extends the read header with the block data:
            offset(uint16 LE, words) + length(uint16 LE, bytes) + data

        It deliberately does **not** touch the OTA firmware characteristic
        (0x1013); it only writes configuration bytes.
        """
        if not confirm:
            raise PermissionError(
                "write_cs_block is persistent/experimental; pass confirm=True"
            )
        header = protocol.build_cs_block_request(offset_words, len(data))
        async with self._session() as s:
            await s._write(protocol.UUID_OTA_CS_BLOCK, header + bytes(data))
            await asyncio.sleep(0.4)
            return True
