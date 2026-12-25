"""Hardware-free unit tests for the protocol, framing and decoding layers."""

import pytest

from schreder_sirius import protocol as P
from schreder_sirius import decode


# ---------------------------------------------------------------------------
# key encoding
# ---------------------------------------------------------------------------
def test_encode_key_right_aligned_ff_padded():
    assert P.encode_key("ABCDEF") == b"\xff\xff" + b"ABCDEF"


def test_encode_key_empty_is_all_ff():
    assert P.encode_key("") == b"\xff" * 8


def test_encode_key_exactly_eight_has_no_padding():
    assert P.encode_key("ABCDEFGH") == b"ABCDEFGH"


def test_encode_key_truncates_to_eight():
    assert P.encode_key("ABCDEFGHIJ") == b"ABCDEFGH"


def test_encode_key_drops_non_ascii():
    # non-ASCII "ä" is dropped, leaving "AB" right-aligned and 0xFF-padded
    assert P.encode_key("AäB") == b"\xff" * 6 + b"AB"


# ---------------------------------------------------------------------------
# request builders
# ---------------------------------------------------------------------------
def test_build_dimming():
    assert P.build_dimming(0x0A) == bytes([0x01, 0x0A])


@pytest.mark.parametrize("bad", [-1, 256, 999])
def test_build_dimming_rejects_out_of_range(bad):
    with pytest.raises(ValueError):
        P.build_dimming(bad)


def test_build_config_read():
    assert P.build_config_read(3, 0, 16) == bytes([0x03, 3, 0, 16])


def test_build_config_read_rejects_zero_length():
    with pytest.raises(ValueError):
        P.build_config_read(3, 0, 0)


def test_build_security_key():
    frame = P.build_security_key("KEY")
    assert frame[0] == 0x13
    assert frame[1:] == b"\xff" * 5 + b"KEY"


def test_build_change_key_carries_both_keys():
    frame = P.build_change_key("OLD", "NEW")
    assert frame[0] == 0x15
    assert frame[1:9] == P.encode_key("OLD")
    assert frame[9:17] == P.encode_key("NEW")


def test_build_cs_block_request_units():
    # offset in words, length in bytes, both uint16 LE
    assert P.build_cs_block_request(10, 20) == bytes([0x0A, 0x00, 0x14, 0x00])


# ---------------------------------------------------------------------------
# response parsing
# ---------------------------------------------------------------------------
def test_parse_config_read_extracts_payload():
    frame = bytes([0x04, 3]) + b"\xAA\xBB\xCC"
    assert P.parse_config_read(frame) == b"\xAA\xBB\xCC"


def test_parse_config_read_clamps_to_present_bytes():
    frame = bytes([0x04, 10]) + b"\x01\x02"  # declares 10, only 2 present
    assert P.parse_config_read(frame) == b"\x01\x02"


def test_parse_config_read_rejects_wrong_opcode():
    with pytest.raises(ValueError):
        P.parse_config_read(bytes([0x02, 0x00]))


def test_parse_security_cfm():
    assert P.parse_security_cfm(bytes([0x14, 0x00])) == 0
    assert P.parse_security_cfm(bytes([0x14, 0x05])) == 5


def test_parse_dimming_cfm():
    assert P.parse_dimming_cfm(bytes([0x02, 0x12, 0x34])) == (0x12, 0x34)
    assert P.parse_dimming_cfm(bytes([0x99])) is None


# ---------------------------------------------------------------------------
# frame reassembly
# ---------------------------------------------------------------------------
def test_expected_length_config_read():
    assert P.expected_frame_length(bytes([0x04, 5])) == 7


def test_expected_length_other_is_single_notification():
    assert P.expected_frame_length(bytes([0x14, 0x00])) == 2


def test_reassembler_single_notification_frame():
    r = P.FrameReassembler()
    done = r.feed(bytes([0x14, 0x00]))
    assert done == [bytes([0x14, 0x00])]


def test_reassembler_fragmented_config_read():
    r = P.FrameReassembler()
    # declares 5 payload bytes => total frame length 7
    assert r.feed(bytes([0x04, 5, 0x01, 0x02])) == []  # incomplete
    completed = r.feed(bytes([0x03, 0x04, 0x05]))
    assert completed == [bytes([0x04, 5, 0x01, 0x02, 0x03, 0x04, 0x05])]


def test_reassembler_two_frames_in_one_notification():
    r = P.FrameReassembler()
    blob = bytes([0x04, 1, 0xAA]) + bytes([0x14, 0x00])
    completed = r.feed(blob)
    assert completed == [bytes([0x04, 1, 0xAA]), bytes([0x14, 0x00])]


def test_reassembler_reset():
    r = P.FrameReassembler()
    r.feed(bytes([0x04, 5, 0x01]))
    r.reset()
    assert r.feed(bytes([0x14, 0x00])) == [bytes([0x14, 0x00])]


# ---------------------------------------------------------------------------
# analysis helpers
# ---------------------------------------------------------------------------
def test_printable_runs_finds_serial_like_strings():
    data = b"\x00\x01" + b"PISEA040X" + b"\xff\x00"
    runs = P.printable_runs(data, min_run=4)
    assert ("PISEA040X" in [s for _, s in runs])


def test_printable_runs_respects_min_run():
    assert P.printable_runs(b"\x00AB\x00", min_run=4) == []


# ---------------------------------------------------------------------------
# decoders
# ---------------------------------------------------------------------------
def test_decode_bank_names_known_banks():
    assert decode.decode_bank(3, b"PISEA040X").name == "product_code"
    assert decode.decode_bank(4, b"SAMPLE0123456789").name == "serial_number"
    assert decode.decode_bank(7, b"\x01\x02").name == "diagnostics"
    assert decode.decode_bank(1, b"").name is None


def test_decode_bank_text_strips_padding_dots():
    assert decode.decode_bank(3, b"PISEA040X\x00\x00").text == "PISEA040X"


def test_decode_cs_extracts_bt_address_little_endian():
    # bytes 2..7 hold the address reversed; expect readable MAC form.
    # Placeholder address FF:EE:DD:CC:BB:AA stored little-endian as AA..FF.
    cs = bytes([0x54, 0x00, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF]) + bytes(140 - 8)
    fields = decode.decode_cs(cs)
    assert fields.bt_address == "FF:EE:DD:CC:BB:AA"


def test_decode_cs_extracts_fade_time():
    cs = bytearray(140)
    cs[0x70:0x72] = (2000).to_bytes(2, "little")  # D0 07
    fields = decode.decode_cs(bytes(cs))
    assert fields.fade_time_ms == 2000


def test_decode_cs_handles_short_image():
    fields = decode.decode_cs(b"\x00\x00")
    assert fields.bt_address is None
    assert fields.fade_time_ms is None
