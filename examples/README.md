# Examples

Anonymised sample data so you can see the shape of captured output without a
device. Real identifiers (MAC address, serial number) are replaced with
placeholders such as `AA:BB:CC:DD:EE:FF` and `M9A…`.

- **`sample_dump_state.json`** — the JSON state file that `sirius-ctl dump`
  writes. It records captured Configuration-Store blocks (`cs`, keyed by word
  offset) and EEPROM reads (`eeprom`, keyed by `bank:addr`). The dumper resumes
  from this file after an interrupt or a dropped 8-second window.

To analyse a state file offline (no radio needed), the `schreder_sirius.decode`
module can turn the raw CS bytes into named fields:

```python
import json
from schreder_sirius import decode, protocol

state = json.load(open("sample_dump_state.json", encoding="utf-8"))
cs = bytearray()
for off, hexline in sorted(state["cs"].items(), key=lambda kv: int(kv[0])):
    cs += bytes(int(x, 16) for x in hexline.split())

fields = decode.decode_cs(bytes(cs))
print("BT address:", fields.bt_address)
print("fade time :", fields.fade_time_ms, "ms")
```
