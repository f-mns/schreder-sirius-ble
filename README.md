<!--
Keywords: Schreder BLE, Schréder Sirius, SCHREDER BLE, Teceo, LGIT Sirius,
streetlight Bluetooth control, street light BLE protocol, CSR1010 CSR1011,
CSR uEnergy, reverse engineering, GATT, IoT security, luminaire dimming.
-->

# schreder-sirius-ble

**An open, reverse-engineered control library and CLI for Schréder "SCHREDER BLE" / LGIT *Sirius* Bluetooth Low Energy street-light drivers (Teceo family, CSR101x platform).**

This project is an open, auditable alternative to the proprietary **Schréder Sirius** commissioning app. On a driver you own, it lets you *scan*, *connect*, *authenticate*, *read diagnostics / configuration / EEPROM*, and *dim*. It also documents, in full, how the protocol was reverse-engineered and the security weaknesses that were found along the way.

> These drivers advertise under the generic Bluetooth name **`SCHREDER BLE`**. This repository explains what that device is and what protocol it speaks.

---

## ⚖️ Legal & ethical use — read this first

Street-light luminaires are often **public or municipal infrastructure**. Only use this tool on a device you own or are explicitly authorised to test — unauthorised access to equipment you do not control is illegal in most jurisdictions and can endanger public safety.

Intended uses: owners/operators who want an open alternative to the vendor app, authorised security testing, and education on a real-world BLE IoT protocol. In line with responsible disclosure, the destructive OTA firmware-overwrite path is **documented but deliberately not shipped as a ready-to-run function** (see [`docs/SECURITY.md`](docs/SECURITY.md)).

---

## What it can do

| Capability | Command | Notes |
|---|---|---|
| Discover drivers nearby | `sirius-ctl scan` | matches the `SCHREDER BLE` advertisement |
| Identify a device | `sirius-ctl info` | OTA version, product code, serial number |
| Read EEPROM / memory banks | `sirius-ctl read-bank` | banks 3 (product), 4 (serial), 7 (diagnostics) |
| Read the Configuration Store | `sirius-ctl read-cs` | decodes BT address + dim fade time |
| Set brightness (temporary) | `sirius-ctl dim --level N` | reverts on disconnect (driver behaviour) |
| Probe authentication | `sirius-ctl auth-test` | demonstrates the unauthenticated window |
| Change the access key | `sirius-ctl change-key` | **persistent**, needs `--yes` |
| Read OTA version | `sirius-ctl ota-version` | read-only; the write path is *not* exposed |
| Resume-capable bulk dump | `sirius-ctl dump all` | survives Ctrl-C and the ~8 s window |

---

## Install

```bash
git clone https://github.com/f-mns/schreder-sirius-ble.git
cd schreder-sirius-ble
pip install -e .          # installs the `sirius-ctl` command + the library
```

Requires Python ≥ 3.10 and [`bleak`](https://github.com/hbldh/bleak) (pulled in automatically). On Linux you also need BlueZ and permission to use the adapter.

> The pure-logic layers (`protocol`, `decode`) and the test-suite work **without** a Bluetooth radio, so you can study the protocol on any machine.

---

## Quick start

```bash
# 1. Find your driver (look for the SCHREDER BLE beacon)
sirius-ctl scan

# 2. Identify it
sirius-ctl info --address AA:BB:CC:DD:EE:FF

# 3. Read its configuration store (BT address, dim fade time, ...)
sirius-ctl read-cs --address AA:BB:CC:DD:EE:FF

# 4. Dim it to a low level for a moment (temporary)
sirius-ctl dim --address AA:BB:CC:DD:EE:FF --level 25

# 5. Dump everything, resumably, to a JSON state file
sirius-ctl dump --address AA:BB:CC:DD:EE:FF all
```

You can set `SIRIUS_ADDRESS` in your environment instead of passing `--address` every time.

### As a library

```python
import asyncio
from schreder_sirius import SiriusClient

async def main():
    dev = SiriusClient("AA:BB:CC:DD:EE:FF")
    info = await dev.info()
    print(info.product_code, info.serial_number, info.ota_version)
    await dev.dim(25)                      # temporary
    banks = await dev.read_banks([3, 4, 7])

asyncio.run(main())
```

---

## How it speaks, in one picture

```
            Bluetooth LE GATT
  ┌──────────────────────────────────────────────────────────┐
  │ Advertised name:  "SCHREDER BLE"                           │
  │ Base UUID:        ....d102-11e1-9b23-00025b00a5a5          │
  ├───────────────── OTA service 0x1016 ──────────────────────┤
  │ 0x1011 read   OTA version                                  │
  │ 0x1013 r/w    current app  →  WRITE = OTA (firmware!)      │
  │ 0x1014 notify data transfer (Configuration-Store blocks)   │
  │ 0x1018 write  request a CS block: offset(words)+len(bytes) │
  ├──────────── Serial / UART bridge service 0x5403 ──────────┤
  │ 0x5404 write+notify  application protocol to the lamp MCU: │
  │   0x01 dim  · 0x03 config-read → 0x04 · 0x07 status        │
  │   0x13 key-auth → 0x14 · 0x15 change-key                   │
  └──────────────────────────────────────────────────────────┘
```

Full byte-level detail is in [`docs/PROTOCOL.md`](docs/PROTOCOL.md).

---

## Documentation

This repo is as much a **write-up** as it is a tool. Start wherever fits you:

| Doc | What's inside |
|---|---|
| [`docs/REVERSE-ENGINEERING.md`](docs/REVERSE-ENGINEERING.md) | The whole journey: tools, hypotheses, dead ends, how each fact was confirmed. Read this to learn *how* it was done. |
| [`docs/PROTOCOL.md`](docs/PROTOCOL.md) | Complete protocol reference: GATT table, every opcode, request/response byte layouts, framing. |
| [`docs/HARDWARE.md`](docs/HARDWARE.md) | The CSR101x / CSR µEnergy chip, its four memory regions, and where things live. |
| [`docs/MEMORY-MAP.md`](docs/MEMORY-MAP.md) | Annotated byte maps of the Configuration Store and EEPROM banks. |
| [`docs/SECURITY.md`](docs/SECURITY.md) | The two vulnerabilities (unauthenticated window + unsigned OTA), impact, and responsible disclosure. |

---

## Project layout

```
schreder_sirius/
  protocol.py    pure logic: opcodes, key encoding, frame reassembly, decoders
  decode.py      Configuration-Store / EEPROM field decoding
  transport.py   the only BLE/bleak-dependent layer (sessions, pairing, notifies)
  client.py      high-level "remote control" API
  cli.py         the sirius-ctl command-line tool
docs/            the full reverse-engineering write-up
examples/        anonymised sample dumps
tests/           hardware-free unit tests (run with: pytest)
```

---

## Status & contributing

Beta. The read/dim/auth paths are verified against the hardware; the Configuration-Store **write-back** is experimental (persistence was never confirmed — see the docs). Issues and PRs that add verified facts, more decoded fields, or support for sibling products are welcome. Please keep contributions to equipment you are authorised to test.

## License

MIT — see [`LICENSE`](LICENSE).
