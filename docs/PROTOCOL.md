# Protocol reference — Schréder / Sirius BLE street-light driver

This is the complete, byte-level reference for the application protocol spoken
by the Schréder **`SCHREDER BLE`** / LGIT *Sirius* luminaire driver. Everything
here is implemented in [`schreder_sirius/protocol.py`](../schreder_sirius/protocol.py)
and covered by tests in [`tests/test_protocol.py`](../tests/test_protocol.py).

All multi-byte integers are **little-endian** unless stated otherwise.

---

## 1. Advertisement & GATT layout

The driver advertises under the fixed, generic device name:

```
SCHREDER BLE
```

All vendor-specific attributes share one 128-bit base UUID; only the 16-bit
short field changes:

```
0000XXXX-d102-11e1-9b23-00025b00a5a5
         └──── BASE_UUID ────────────┘
```

### OTA / configuration service — `0x1016`

| Short UUID | Props | Name | Purpose |
|---|---|---|---|
| `0x1011` | read | OTA version | bootloader / application version string |
| `0x1013` | read/write | current application | selects the running image. **Writing triggers OTA** — see [SECURITY.md](SECURITY.md). |
| `0x1014` | read/notify | data transfer | channel on which Configuration-Store block bytes arrive |
| `0x1018` | write | CS block request | asks the driver to return a Configuration-Store block |

### Serial / UART bridge service — `0x5403`

| Short UUID | Props | Name | Purpose |
|---|---|---|---|
| `0x5404` | write-without-response + notify | serial data transfer | the real device protocol; requests are written here, replies arrive as notifications |

---

## 2. Serial opcodes (`0x5404`)

A serial frame's first byte is the opcode. Requests are what the client sends;
confirms are what the driver answers with (as one or more notifications).

| Opcode | Direction | Frame | Meaning |
|---|---|---|---|
| `0x01` | → | `01 level` | **Dimming** (temporary). `level` is a raw 0–255 driver level. |
| `0x02` | ← | `02 hi lo` | Dimming confirm / echo. |
| `0x03` | → | `03 bank addr len` | **Config/EEPROM read** request. |
| `0x04` | ← | `04 len data…` | Config read confirm; `len` payload bytes follow. |
| `0x07` | →/← | `07 …` | Status query / configuration-write opcode (write path not used by this tool). |
| `0x0C` | → | `0C …` | EEPROM init (not used). |
| `0x13` | → | `13 key8` | **Security key** (authenticate). `key8` is 8 bytes (see §4). |
| `0x14` | ← | `14 status` | Security confirm. `status == 0x00` means accepted. |
| `0x15` | → | `15 cur8 new8` | **Change key**: current key then new key, 8 bytes each. |

> The tool never emits `0x07` (write) or `0x0C` on its own — they belong to the
> write/initialisation paths that the responsible-disclosure analysis
> deliberately avoided.

---

## 3. GATT-level Configuration-Store read (`0x1018` → `0x1014`)

The Configuration Store (CS) is read through the OTA service, not the serial
bridge. Write a 4-byte request to `0x1018`:

```
offset_words (uint16 LE)  |  length_bytes (uint16 LE)
```

**Unit quirk:** the offset is counted in **16-bit words**, the length in
**bytes**. To read the first 20-byte block you write `00 00 14 00`
(offset 0 words, length 20 bytes). The CS data then arrives as one or more
notifications on `0x1014`.

The product's meaningful CS payload is **140 bytes** = seven 20-byte blocks at
word offsets 0, 10, 20, 30, 40, 50, 60. See [MEMORY-MAP.md](MEMORY-MAP.md).

---

## 4. Access-key encoding

The access key is ASCII, **right-aligned** in an 8-byte field and
**left-padded with `0xFF`**. Keys longer than 8 characters are truncated to
the first 8 (this matches the app). Examples:

| Key | On the wire (8 bytes) |
|---|---|
| `ABCDEF` | `FF FF 41 42 43 44 45 46` |
| `` (empty) | `FF FF FF FF FF FF FF FF` |
| `ABCDEFGH` | `41 42 43 44 45 46 47 48` |

There are two keys in the product: a **master key** and a **custom key**.
Changing a key (`0x15`) requires sending the **currently valid** key alongside
the new one.

---

## 5. Response framing & reassembly

BLE notifications are limited by the ATT MTU, so long `0x04` config-read
replies are fragmented across several notifications. Reassembly rule:

- The **first** notification of a config-read confirm (`0x04`) declares its
  payload length in byte 1, so the **total frame length is `len + 2`**.
- Every other frame type is assumed complete in a single notification.
- Keep concatenating notifications until `buffer >= expected`; a trailing
  fragment may begin the next frame.

This is implemented by `FrameReassembler` and verified for the single-frame,
fragmented, and two-frames-in-one-notification cases.

Worked example (reading 5 bytes):

```
request  (0x5404) : 03 03 00 05            ; read bank 3, addr 0, len 5
notify 1 (0x5404) : 04 05 50 49 53         ; opcode, len=5, "PIS"
notify 2 (0x5404) : 45 41                  ; "EA"   → frame complete (7 bytes)
decoded payload   : 50 49 53 45 41  = "PISEA"
```

---

## 6. The ~8-second window

After connecting, the driver accepts commands for only about **8 seconds**,
**without requiring a key first** — reads of diagnostics, CS and EEPROM all
succeed unauthenticated in this window. If no valid key is sent within the
window, the driver drops the link and a fresh pairing is required.

Practical consequences, handled by the tool:

- Long reads must be **chunked and resumed** across reconnects
  (`sirius-ctl dump` saves progress after every successful read).
- Sending a valid key keeps the session usable beyond the window.
- This window is a **timing gate, not access control** — see
  [SECURITY.md](SECURITY.md).
