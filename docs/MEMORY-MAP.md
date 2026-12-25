# Memory map — Configuration Store & EEPROM banks

Annotated byte maps from a Teceo-series driver unit. Offsets that were never
confirmed are left blank rather than guessed. Decoding is implemented in
[`schreder_sirius/decode.py`](../schreder_sirius/decode.py).

---

## Configuration Store (CS)

- Read via `0x1018` (request) → `0x1014` (notifications). See
  [PROTOCOL.md](PROTOCOL.md) §3.
- Addressed in **16-bit words**; delivered in **20-byte (10-word) blocks**.
- Meaningful payload: **140 bytes** = 7 blocks at word offsets 0, 10, …, 60.

```
word  byte     block   bytes (example, redacted)                      meaning
----  ------   -----   --------------------------------------------   ---------------------------
   0  0x0000   0       54 00 | AA AA AA AA AA AA | 20 00 00 ...        header + BT address (bytes 2..7, little-endian)
  10  0x0014   1       ... 28 00 00 00 06 00 FF F7                     (partly mapped)
  20  0x0028   2       E5 3F 00 00 00 3F 30 75 98 3A ...               (dim/operating parameters)
  30  0x003C   3       00 00 00 00 00 00 00 00 ...                     empty
  40  0x0050   4       ... 0A 00 0F 80 44 47 6D 09                     (partly mapped)
  50  0x0064   5       35 0A 34 0A 00 41 40 00 00 10 01 00 [D0 07] ... FADE TIME at block byte 12..13
  60  0x0078   6       E2 04 06 FF FD 0A 05 00 00 ...                  (partly mapped)
```

### Confirmed CS fields

| Byte offset | Type | Field | Notes |
|---|---|---|---|
| `0x02`–`0x07` | 6 bytes, little-endian | **Bluetooth address** | stored reversed; `decode_cs` renders it as `XX:XX:XX:XX:XX:XX` |
| `0x70`–`0x71` | uint16 LE | **dim fade time (ms)** | block 5, bytes 12–13. `D0 07` = `0x07D0` = **2000 ms** |

### CS "user keys" (configuration slots — NOT the access key)

From the app's `UserKeyConfiguration.java`:

| Slot | Meaning | Values |
|---|---|---|
| `userkey0` | OTA upgrade behaviour | 1–4 |
| `userkey1` | OTA confirmation method | 1–4 |

These are easy to mistake for the access key when scanning the dump — they are
not. The access key is **not present anywhere in the CS**.

### Persistent fade time — the plausible write (unconfirmed)

To change the fade time persistently you would rewrite block 5 with new bytes
at offset `0x70`, e.g. `40 1F` for 8000 ms. The candidate on-wire write to
`0x1018` is the read header **followed by the 20 bytes of block data**:

```
offset_words(uint16 LE) | length_bytes(uint16 LE) | <20 data bytes>
      32 00 (=word 50)  |      14 00 (=20)         | 35 0A 34 ... 40 1F ... 
```

> ⚠️ **Not confirmed.** The original PoC sent only the 4-byte header and never
> the data, so CS write-back persistence was never proven. `write_cs_block()`
> exposes this for **authorised bench testing only**, behind `confirm=True`.
> Always read the block back and verify.

---

## EEPROM / vendor memory banks

- Read via serial `03 bank addr len` → `04 len data…`.
- Only banks **3, 4, 7** answer; 0–2, 5–6, 8–15 are silent = **absent**.

| Bank | Content | Encoding | Example |
|---|---|---|---|
| 3 | **Product code** | ASCII | `PISEA040X` |
| 4 | **Serial number** | ASCII | `M9A…` *(redacted)* |
| 7 | **Diagnostics** | binary telemetry | layout not fully mapped |

A silent bank is genuinely absent — a locked driver fails earlier, at the
connection stage, not by returning empty reads.
