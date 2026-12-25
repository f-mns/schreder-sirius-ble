"""
Command-line interface for schreder_sirius.

Run ``sirius-ctl --help`` (or ``python -m schreder_sirius --help``) for the list
of sub-commands. The CLI mirrors the :class:`SiriusClient` API and adds a
resume-capable bulk dumper for slow, window-limited reads.

    sirius-ctl scan
    sirius-ctl info      --address AA:BB:CC:DD:EE:FF
    sirius-ctl read-bank --address AA:BB:CC:DD:EE:FF --banks 3 4 7
    sirius-ctl read-cs   --address AA:BB:CC:DD:EE:FF
    sirius-ctl dim       --address AA:BB:CC:DD:EE:FF --level 25
    sirius-ctl auth-test --address AA:BB:CC:DD:EE:FF [--key MYKEY]
    sirius-ctl dump      --address AA:BB:CC:DD:EE:FF all

Only use against devices you own or are explicitly authorised to test.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime

from . import __version__, decode, protocol
from .client import SiriusClient
from .transport import SiriusSession

BANNER_LEGAL = (
    "Use only against Bluetooth LE street-light drivers you own or are "
    "explicitly authorised to test. Street lighting is usually public/"
    "municipal infrastructure; unauthorised access is illegal."
)


# ---------------------------------------------------------------------------
# small output helpers
# ---------------------------------------------------------------------------
def _print_json(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _resolve_address(args) -> str:
    addr = args.address or os.environ.get("SIRIUS_ADDRESS")
    if not addr:
        sys.exit(
            "error: no device address. Pass --address AA:BB:CC:DD:EE:FF "
            "or set SIRIUS_ADDRESS (run 'sirius-ctl scan' to find one)."
        )
    return addr


def _client(args) -> SiriusClient:
    return SiriusClient(
        _resolve_address(args),
        pair=not args.no_pair,
        verbose=not args.quiet,
    )


# ---------------------------------------------------------------------------
# sub-command implementations
# ---------------------------------------------------------------------------
async def cmd_scan(args) -> None:
    results = await SiriusClient.scan(timeout=args.timeout)
    if args.json:
        _print_json(results)
        return
    if not results:
        print("no BLE devices found.")
        return
    for d in results:
        mark = "  <== SCHREDER BLE / Sirius?" if d["is_target"] else ""
        rssi = d["rssi"] if d["rssi"] is not None else "?"
        print(f"  {d['address']}   RSSI={rssi}   {d['name']}{mark}")


async def cmd_info(args) -> None:
    info = await _client(args).info()
    data = {
        "address": info.address,
        "ota_version": info.ota_version,
        "product_code": info.product_code,
        "serial_number": info.serial_number,
        "banks": info.banks,
    }
    if args.json:
        _print_json(data)
    else:
        print(f"Device     : {info.address}")
        print(f"OTA version: {info.ota_version}")
        print(f"Product    : {info.product_code}")
        print(f"Serial     : {info.serial_number}")
        for b, v in info.banks.items():
            print(f"Bank {b:<3}  : {v}")


async def cmd_read_bank(args) -> None:
    banks = await _client(args).read_banks(
        args.banks, start=args.start, end=args.end, chunk=args.chunk, key=args.key
    )
    out = {}
    for res in decode.summarise_banks(banks):
        out[res.bank] = {"name": res.name, "hex": res.hex, "ascii": res.text}
        if not args.json:
            print(f"=== Bank {res.bank} ({res.name or 'unknown'}) ===")
            print(f"  hex  : {res.hex}")
            print(f"  ascii: {res.text}")
    if args.json:
        _print_json(out)
    if args.output:
        _write_output(args.output, {"address": _resolve_address(args), "banks": out})


async def cmd_read_cs(args) -> None:
    cs = await _client(args).read_cs(max_words=args.max_words)
    fields = decode.decode_cs(cs)
    out = {
        "length": fields.raw_len,
        "hex": protocol.hexstr(cs),
        "bt_address": fields.bt_address,
        "fade_time_ms": fields.fade_time_ms,
        "printable_runs": fields.printable,
    }
    if args.json:
        _print_json(out)
    else:
        print(f"CS length  : {fields.raw_len} bytes")
        print(f"BT address : {fields.bt_address}")
        print(f"Fade time  : {fields.fade_time_ms} ms")
        print(f"ASCII runs : {fields.printable}")
        print(protocol.hexstr(cs))
    if args.output:
        _write_output(args.output, {"address": _resolve_address(args), "cs": out})


async def cmd_dim(args) -> None:
    res = await _client(args).dim(args.level)
    if res is None:
        print("no confirm frame (level may still have been applied, temporarily).")
    else:
        print(f"dimming confirm: hi=0x{res[0]:02X} lo=0x{res[1]:02X} "
              f"(temporary; reverts on disconnect)")


async def cmd_auth_test(args) -> None:
    res = await _client(args).auth_test(key=args.key)
    _print_json(res)


async def cmd_change_key(args) -> None:
    if not args.yes:
        sys.exit("refused: key change is persistent. Re-run with --yes to confirm.")
    status = await _client(args).change_key(
        args.current, args.new, confirm=True
    )
    if status is None:
        print("no response (timeout).")
    else:
        print(f"change-key status: 0x{status:02X} ({'OK' if status == 0 else 'rejected'})")


async def cmd_ota_version(args) -> None:
    # Read-only. The OTA *write* path (0x1013) is intentionally NOT exposed as a
    # command; see docs/SECURITY.md for the full write-up of why.
    async with SiriusSession(
        _resolve_address(args), pair=not args.no_pair, verbose=not args.quiet
    ) as s:
        ver = await s.read_char(protocol.UUID_OTA_VERSION)
        print(f"OTA version: {protocol.hexstr(ver)}")


# ---- resume-capable bulk dumper -----------------------------------------
async def cmd_dump(args) -> None:
    """Resume-capable dump of CS + EEPROM across the ~8s window reconnects.

    Progress is saved to a JSON state file after every successful read, so the
    job survives Ctrl-C and window drops: just run it again to continue.
    """
    address = _resolve_address(args)
    state = _load_state(args.state, address)
    do_cs = args.what in ("cs", "all")
    do_ee = args.what in ("eeprom", "all")

    for cycle in range(1, args.cycles + 1):
        pend_cs = _pending_cs(state, args.cs_max_words) if do_cs else []
        pend_ee = _pending_ee(state, args.banks, args.chunk) if do_ee else []
        if not pend_cs and not pend_ee:
            print("[ok] nothing left to read.")
            break
        print(f"\n=== cycle {cycle}/{args.cycles} "
              f"(pending CS={len(pend_cs)}, EEPROM={len(pend_ee)}) ===")
        progressed = await _dump_cycle(
            address, args, state, pend_cs, pend_ee
        )
        if not progressed:
            await asyncio.sleep(args.gap)

    _print_json(_dump_report(state))
    print(f"\nstate: {args.state}")


async def _dump_cycle(address, args, state, pend_cs, pend_ee) -> bool:
    progressed = False
    try:
        session = SiriusSession(address, pair=not args.no_pair, verbose=not args.quiet)
        await session.connect()
    except Exception as exc:  # noqa: BLE001
        print(f"  [x] connect failed: {exc}")
        return False
    try:
        for offset in pend_cs:
            if not session.is_connected:
                break
            data = await session.request_cs_block(
                protocol.build_cs_block_request(offset, 20)
            )
            if data:
                state["cs"][str(offset)] = protocol.hexstr(data)
                _save_state(args.state, state)
                progressed = True
                print(f"  [cs {offset:4d}] {protocol.hexstr(data)}")
        for bank, addr in pend_ee:
            if not session.is_connected:
                break
            length = min(args.chunk, 256 - addr)
            frame = await session.request_serial(
                protocol.build_config_read(bank, addr, length),
                expect_op=protocol.Op.CONFIG_READ_CFM,
                timeout=1.2,
            )
            key = f"{bank}:{addr}"
            if frame:
                payload = protocol.parse_config_read(frame)
                state["eeprom"][key] = protocol.hexstr(payload)
                progressed = True
                print(f"  [ee {bank}:{addr:3d}] {protocol.hexstr(payload)}")
            else:
                state["eeprom"][key] = ""  # mark visited so resume advances
            _save_state(args.state, state)
    finally:
        await session.disconnect()
    return progressed


# ---------------------------------------------------------------------------
# dump state helpers
# ---------------------------------------------------------------------------
def _load_state(path: str, address: str) -> dict:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
            st.setdefault("cs", {})
            st.setdefault("eeprom", {})
            return st
        except Exception:  # noqa: BLE001
            pass
    return {"address": address, "created": datetime.now().isoformat(timespec="seconds"),
            "cs": {}, "eeprom": {}}


def _save_state(path: str, state: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _pending_cs(state: dict, max_words: int, step: int = 10) -> list[int]:
    done = {int(k) for k in state["cs"]}
    return [o for o in range(0, max_words, step) if o not in done]


def _pending_ee(state: dict, banks: list[int], chunk: int) -> list[tuple[int, int]]:
    out = []
    for bank in banks:
        for addr in range(0, 256, chunk):
            if f"{bank}:{addr}" not in state["eeprom"]:
                out.append((bank, addr))
    return out


def _dump_report(state: dict) -> dict:
    cs_items = sorted(((int(k), v) for k, v in state["cs"].items()))
    cs_bytes = bytearray()
    for _, v in cs_items:
        cs_bytes += bytes(int(x, 16) for x in v.split())
    fields = decode.decode_cs(bytes(cs_bytes))
    return {
        "cs_blocks": len(cs_items),
        "cs_bytes": len(cs_bytes),
        "cs_fields": {
            "bt_address": fields.bt_address,
            "fade_time_ms": fields.fade_time_ms,
            "printable_runs": fields.printable,
        },
        "eeprom_cells": len(state["eeprom"]),
    }


def _write_output(path: str, obj) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
    print(f"[+] written: {path}")


# ---------------------------------------------------------------------------
# argument parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sirius-ctl",
        description="Control & analysis CLI for the Schréder 'SCHREDER BLE' / "
                    "Sirius BLE street-light driver (Teceo family).",
        epilog=BANNER_LEGAL,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    def common(sp):
        sp.add_argument("-a", "--address", help="device BLE address / MAC "
                        "(or set SIRIUS_ADDRESS)")
        sp.add_argument("--no-pair", action="store_true",
                        help="skip remove+pair (already bonded)")
        sp.add_argument("--quiet", action="store_true", help="less chatter")
        sp.add_argument("--json", action="store_true", help="machine-readable output")

    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("scan", help="scan for nearby drivers")
    sp.add_argument("--timeout", type=float, default=8.0)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_scan)

    sp = sub.add_parser("info", help="read OTA version, product code, serial")
    common(sp)
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("read-bank", help="read EEPROM/memory banks")
    common(sp)
    sp.add_argument("--banks", type=int, nargs="+", default=[3, 4, 7])
    sp.add_argument("--start", type=int, default=0)
    sp.add_argument("--end", type=int, default=255)
    sp.add_argument("--chunk", type=int, default=16)
    sp.add_argument("--key", default=None, help="authenticate first (optional)")
    sp.add_argument("-o", "--output", default=None)
    sp.set_defaults(func=cmd_read_bank)

    sp = sub.add_parser("read-cs", help="read the Configuration Store")
    common(sp)
    sp.add_argument("--max-words", type=int, default=80)
    sp.add_argument("-o", "--output", default=None)
    sp.set_defaults(func=cmd_read_cs)

    sp = sub.add_parser("dim", help="set a TEMPORARY brightness level (0..255)")
    common(sp)
    sp.add_argument("--level", type=int, required=True, help="0..255 raw level")
    sp.set_defaults(func=cmd_dim)

    sp = sub.add_parser("auth-test", help="probe the authentication behaviour")
    common(sp)
    sp.add_argument("--key", default=None, help="key to test; omit to test "
                    "the unauthenticated read window")
    sp.set_defaults(func=cmd_auth_test)

    sp = sub.add_parser("change-key", help="change the access key (PERSISTENT)")
    common(sp)
    sp.add_argument("--current", required=True, help="current (valid) key")
    sp.add_argument("--new", required=True, help="new key (<=8 chars)")
    sp.add_argument("--yes", action="store_true", help="confirm the persistent change")
    sp.set_defaults(func=cmd_change_key)

    sp = sub.add_parser("ota-version", help="read the OTA version (read-only)")
    common(sp)
    sp.set_defaults(func=cmd_ota_version)

    sp = sub.add_parser("dump", help="resume-capable CS+EEPROM dump")
    common(sp)
    sp.add_argument("what", choices=["cs", "eeprom", "all"], default="all", nargs="?")
    sp.add_argument("--banks", type=int, nargs="+", default=[3, 4, 7])
    sp.add_argument("--chunk", type=int, default=16)
    sp.add_argument("--cs-max-words", type=int, default=80)
    sp.add_argument("--cycles", type=int, default=40)
    sp.add_argument("--gap", type=float, default=1.0)
    sp.add_argument("--state", default="sirius_dump_state.json")
    sp.set_defaults(func=cmd_dump)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        asyncio.run(args.func(args))
        return 0
    except KeyboardInterrupt:
        print("\n[i] aborted. Progress (if any) is saved; just run again.")
        return 130
    except PermissionError as exc:
        print(f"refused: {exc}")
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
