"""
Protocol layer for the Schréder "SCHREDER BLE" / LGIT Sirius street-light driver.

This module is **pure logic**: it has no Bluetooth dependency and performs no I/O.
Everything here can be unit-tested on a machine without a radio. It encodes the
reverse-engineered application protocol that the Schréder *Sirius* commissioning
app speaks to the Teceo-series LED driver over Bluetooth Low Energy.

The knowledge captured here was recovered by decompiling the Sirius Android app
(ConnectionManager.java, UserKeyConfiguration.java) and observing a driver unit.

See ../docs/PROTOCOL.md and ../docs/REVERSE-ENGINEERING.md for details.

Only use this against devices you own or are explicitly authorised to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

# ---------------------------------------------------------------------------
# GATT layout
# ---------------------------------------------------------------------------
# The driver advertises under the generic beacon/device name below. This string
# is the single most useful discovery keyword for the whole product family.
ADVERTISED_NAME = "SCHREDER BLE"

# 128-bit base UUID. All vendor characteristics share this suffix; only the
# first 16-bit field changes.
BASE_UUID = "d102-11e1-9b23-00025b00a5a5"


def uuid16(short: int) -> str:
    """Expand a 16-bit vendor short UUID into the full 128-bit string."""
    return f"0000{short:04x}-{BASE_UUID}"


# --- OTA / configuration-store service (0x1016) ---------------------------
UUID_OTA_SERVICE = uuid16(0x1016)
UUID_OTA_VERSION = uuid16(0x1011)   # read   : OTA bootloader / app version
UUID_OTA_CURRENT = uuid16(0x1013)   # r/w    : "current application" selector.
#                                               WRITING THIS IS THE OTA TRIGGER.
#                                               Unauthenticated + unsigned => bricking.
UUID_OTA_DATA = uuid16(0x1014)      # notify : data-transfer channel (CS block bytes)
UUID_OTA_CS_BLOCK = uuid16(0x1018)  # write  : request a Configuration-Store block

# --- Serial / UART bridge service (0x5403) --------------------------------
# A proprietary UART bridge to the lamp's MCU. This is where the real device
# conversation happens.
UUID_SERIAL_SERVICE = uuid16(0x5403)
UUID_SERIAL = uuid16(0x5404)        # write-no-response + notify


# ---------------------------------------------------------------------------
# Serial application opcodes (first byte of a 0x5404 frame)
# ---------------------------------------------------------------------------
class Op(IntEnum):
    """Application-level opcodes carried over the 0x5404 UART bridge.

    Request opcodes are what we send; confirm opcodes are what the driver
    answers with on the 0x5404 notify channel.
    """

    DIMMING_REQ = 0x01          # [0x01, level]            -> DIMMING_CFM
    DIMMING_CFM = 0x02          # [0x02, hi, lo]
    CONFIG_READ_REQ = 0x03      # [0x03, bank, addr, len]  -> CONFIG_READ_CFM
    CONFIG_READ_CFM = 0x04      # [0x04, len, data...]
    CONFIG_WRITE_REQ = 0x07     # [0x07, bank, addr, len, data...]  (write path)
    STATUS_REQ = 0x07           # historically also used as a status query
    EEPROM_INIT = 0x0C          # initialisation (not used by this tool)
    SECURITY_KEY_REQ = 0x13     # [0x13] + key8            -> SECURITY_KEY_CFM
    SECURITY_KEY_CFM = 0x14     # [0x14, status]  (status == 0 -> accepted)
    CHANGE_KEY_REQ = 0x15       # [0x15] + current_key8 + new_key8


# Opcodes the tool will never emit on its own: they belong to destructive or
# unused paths and exist here only so decoders can *name* them if seen.
DESTRUCTIVE_OPCODES = frozenset({Op.CONFIG_WRITE_REQ, Op.EEPROM_INIT})

KEY_LEN = 8  # access key is padded/truncated to exactly 8 bytes on the wire
KEY_PAD = 0xFF  # left padding byte


# ---------------------------------------------------------------------------
# Access key encoding
# ---------------------------------------------------------------------------
def encode_key(key: str) -> bytes:
    """Encode an access key exactly as the Sirius app does.

    The key is ASCII, right-aligned in an 8-byte field and left-padded with
    0xFF. Keys longer than 8 characters are truncated to the first 8 (matching
    the app). Non-ASCII characters are dropped.

        encode_key("ABCDEF") == b"\\xff\\xffABCDEF"
        encode_key("")       == b"\\xff" * 8
    """
    raw = key.encode("ascii", "ignore")[:KEY_LEN]
    return bytes([KEY_PAD] * (KEY_LEN - len(raw))) + raw


# ---------------------------------------------------------------------------
# Request builders (what we send on 0x5404)
# ---------------------------------------------------------------------------
def build_dimming(level: int) -> bytes:
    """Build a temporary dimming command.

    ``level`` is a raw 0..255 driver level (NOT a percentage). The effect is
    temporary: the driver reverts to its configured output after disconnect.
    To change the level persistently you must rewrite the Configuration Store
    (see MEMORY-MAP.md), which is a different, gated operation.
    """
    if not 0 <= level <= 0xFF:
        raise ValueError("dimming level must be 0..255")
    return bytes([Op.DIMMING_REQ, level])


def build_config_read(bank: int, addr: int, length: int) -> bytes:
    """Build an EEPROM / memory-bank read request: [0x03, bank, addr, len]."""
    for name, v in (("bank", bank), ("addr", addr), ("length", length)):
        if not 0 <= v <= 0xFF:
            raise ValueError(f"{name} must be 0..255")
    if length == 0:
        raise ValueError("length must be >= 1")
    return bytes([Op.CONFIG_READ_REQ, bank & 0xFF, addr & 0xFF, length & 0xFF])


def build_security_key(key: str) -> bytes:
    """Build an authentication request: [0x13] + 8-byte padded key."""
    return bytes([Op.SECURITY_KEY_REQ]) + encode_key(key)


def build_change_key(current_key: str, new_key: str) -> bytes:
    """Build a key-change request: [0x15] + current_key8 + new_key8.

    Changing the key requires proving knowledge of the *current* key, so both
    are sent. The change is persistent on the device.
    """
    return bytes([Op.CHANGE_KEY_REQ]) + encode_key(current_key) + encode_key(new_key)


def build_cs_block_request(offset_words: int, length_bytes: int) -> bytes:
    """Build a Configuration-Store block read for the 0x1018 characteristic.

    IMPORTANT unit quirk recovered from the app:
      * ``offset`` is counted in 16-bit WORDS,
      * ``length`` is counted in BYTES,
    both little-endian uint16. The CS data comes back as notifications on the
    0x1014 (OTA data) characteristic.
    """
    if not 0 <= offset_words <= 0xFFFF:
        raise ValueError("offset_words must fit in uint16")
    if not 1 <= length_bytes <= 0xFFFF:
        raise ValueError("length_bytes must be 1..65535")
    return offset_words.to_bytes(2, "little") + length_bytes.to_bytes(2, "little")


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------
@dataclass
class ConfigReadResult:
    bank: int
    addr: int
    data: bytes

    @property
    def is_empty(self) -> bool:
        return len(self.data) == 0


def parse_config_read(frame: bytes) -> bytes:
    """Extract the payload from a [0x04, len, data...] CONFIG_READ confirm frame.

    Returns the ``len`` payload bytes (clamped to what is actually present).
    Raises ValueError if the frame is not a config-read confirm.
    """
    if len(frame) < 2 or frame[0] != Op.CONFIG_READ_CFM:
        raise ValueError("not a CONFIG_READ_CFM frame")
    declared = frame[1]
    return frame[2 : 2 + declared]


def parse_security_cfm(frame: bytes) -> int:
    """Return the status byte of a [0x14, status] auth confirm. 0 == accepted."""
    if len(frame) < 2 or frame[0] != Op.SECURITY_KEY_CFM:
        raise ValueError("not a SECURITY_KEY_CFM frame")
    return frame[1]


def parse_dimming_cfm(frame: bytes) -> tuple[int, int] | None:
    """Return (hi, lo) echoed by a [0x02, hi, lo] dimming confirm, else None."""
    if len(frame) < 3 or frame[0] != Op.DIMMING_CFM:
        return None
    return frame[1], frame[2]


def expected_frame_length(first_notification: bytes) -> int:
    """Given the first notification of a frame, return the total expected length.

    Config-read confirms (0x04) declare their payload length in byte 1, so the
    whole frame is ``len + 2``. Every other frame type is assumed to be fully
    contained in this single notification.
    """
    if not first_notification:
        return 0
    if first_notification[0] == Op.CONFIG_READ_CFM and len(first_notification) >= 2:
        return first_notification[1] + 2
    return len(first_notification)


# ---------------------------------------------------------------------------
# Notification reassembler
# ---------------------------------------------------------------------------
class FrameReassembler:
    """Reassembles fragmented 0x5404 notifications into complete frames.

    BLE notifications are capped by the ATT MTU, so a long CONFIG_READ_CFM
    arrives in several chunks. This class stitches them back together using the
    length field of the first chunk, and hands finished frames to a callback.

    It is deliberately synchronous and I/O-free so it can be unit-tested; the
    transport layer wires its :meth:`feed` to the BLE notify callback.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self._expected = 0
        self.frames: list[bytes] = []

    def feed(self, data: bytes) -> list[bytes]:
        """Feed one raw notification. Returns the list of frames completed by it."""
        data = bytes(data)
        if not data:
            return []
        completed: list[bytes] = []
        if self._expected == 0:
            self._expected = expected_frame_length(data)
            self._buf = bytearray(data)
        else:
            self._buf.extend(data)

        while self._expected and len(self._buf) >= self._expected:
            frame = bytes(self._buf[: self._expected])
            del self._buf[: self._expected]
            self.frames.append(frame)
            completed.append(frame)
            # A trailing fragment may start the next frame.
            if self._buf:
                self._expected = expected_frame_length(bytes(self._buf))
            else:
                self._expected = 0
        return completed

    def reset(self) -> None:
        self._buf.clear()
        self._expected = 0
        self.frames.clear()


# ---------------------------------------------------------------------------
# Helpers for presentation / analysis
# ---------------------------------------------------------------------------
def hexstr(data: bytes, sep: str = " ") -> str:
    return sep.join(f"{b:02X}" for b in data)


def ascii_view(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def printable_runs(data: bytes, min_run: int = 4) -> list[tuple[int, str]]:
    """Find runs of printable alphanumeric bytes (candidate keys/identifiers)."""
    def is_alnum(b: int) -> bool:
        return (0x30 <= b <= 0x39) or (0x41 <= b <= 0x5A) or (0x61 <= b <= 0x7A)

    hits: list[tuple[int, str]] = []
    run = bytearray()
    start: int | None = None
    for i, b in enumerate(data):
        if is_alnum(b):
            if start is None:
                start = i
            run.append(b)
        else:
            if len(run) >= min_run and start is not None:
                hits.append((start, run.decode("ascii")))
            run.clear()
            start = None
    if len(run) >= min_run and start is not None:
        hits.append((start, run.decode("ascii")))
    return hits
