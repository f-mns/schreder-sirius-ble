"""
Decoders that turn raw Configuration-Store / EEPROM bytes into named fields.

Every field here was mapped empirically from driver dumps and cross-checked
against the decompiled Sirius app. Offsets that were never confirmed are
intentionally left out rather than guessed. See ../docs/MEMORY-MAP.md for the
annotated byte maps.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .protocol import ascii_view, hexstr, printable_runs

# Configuration Store geometry (recovered from the app's block reads).
# The CS is read in 10-word (20-byte) blocks; the meaningful payload of this
# product spans 7 blocks = 140 bytes.
CS_BLOCK_WORDS = 10
CS_BLOCK_BYTES = 20
CS_PAYLOAD_BYTES = 140

# Known EEPROM/memory banks that return data (all others stay silent = absent).
KNOWN_BANKS = {
    3: "product_code",
    4: "serial_number",
    7: "diagnostics",
}


@dataclass
class CsFields:
    """Decoded, human-meaningful fields from the Configuration Store."""

    bt_address: str | None = None          # the module's Bluetooth address
    fade_time_ms: int | None = None        # dim fade-in/out duration
    raw_len: int = 0
    printable: list[tuple[int, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def decode_cs(cs: bytes) -> CsFields:
    """Decode the flat Configuration-Store byte image into known fields.

    Known layout (byte offsets into the 140-byte CS payload):
      * 0x02..0x07  Bluetooth address, stored little-endian (reversed on wire)
      * 0x70..0x71  fade time in milliseconds, uint16 little-endian
                    (CS block 5, bytes 12..13; e.g. ``D0 07`` = 2000 ms)
    """
    out = CsFields(raw_len=len(cs))

    if len(cs) >= 8:
        addr_le = cs[2:8]
        out.bt_address = ":".join(f"{b:02X}" for b in reversed(addr_le))

    # Fade time lives in block 5 (word offset 50 -> byte 100 = 0x64), at the
    # 12th/13th byte of that block -> 0x64 + 12 = 0x70.
    fade_off = 0x70
    if len(cs) >= fade_off + 2:
        out.fade_time_ms = int.from_bytes(cs[fade_off : fade_off + 2], "little")

    out.printable = printable_runs(cs)
    return out


@dataclass
class BankResult:
    bank: int
    name: str | None
    raw: bytes

    @property
    def text(self) -> str:
        return ascii_view(self.raw).strip(".")

    @property
    def hex(self) -> str:
        return hexstr(self.raw)


def decode_bank(bank: int, raw: bytes) -> BankResult:
    """Attach a human name/interpretation to a raw EEPROM bank payload.

    Confirmed banks:
      * 3 -> product code   (e.g. ``PISEA040X``)
      * 4 -> serial number  (16-char alphanumeric, e.g. ``M9A...``)
      * 7 -> diagnostics    (binary telemetry; layout not fully mapped)
    """
    return BankResult(bank=bank, name=KNOWN_BANKS.get(bank), raw=raw)


def summarise_banks(banks: dict[int, bytes]) -> list[BankResult]:
    return [decode_bank(b, raw) for b, raw in sorted(banks.items())]
