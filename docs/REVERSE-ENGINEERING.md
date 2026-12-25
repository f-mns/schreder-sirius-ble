# Protocol analysis notes

A technical account of how the Schréder **`SCHREDER BLE`** / Sirius BLE driver
protocol is structured and how it was worked out, written so that someone new
to BLE reverse engineering can follow the reasoning. For the finished protocol
alone, see [PROTOCOL.md](PROTOCOL.md).

**Scope.** This analysis was carried out on a single Teceo-series driver unit
in a controlled setting, for security assessment and interoperability. Two
sources were combined and cross-checked: static analysis of the vendor's
Sirius Android app, and observation of the driver's BLE behaviour. A fact went
into the protocol only when both sources agreed or it was reproducible.

---

## 1. Platform and GATT layout

The driver advertises under the fixed, generic name `SCHREDER BLE`, with no
per-device individualisation. Its GATT table exposes two custom services under
the base UUID `…d102-11e1-9b23-00025b00a5a5`:

- an **OTA / configuration service** (`0x1016`), and
- a **serial / UART-bridge service** (`0x5403`).

That combination — a standard-looking OTA block plus a vendor UART bridge — is
the signature of the **CSR µEnergy** platform (see [HARDWARE.md](HARDWARE.md)),
which immediately indicates how the device is likely organised internally.

## 2. What the vendor app revealed

Static analysis of the Sirius app turned opaque byte streams into named
intentions. Two classes carried most of the information:

- **`ConnectionManager.java`** — the command set: dimming (`0x01`),
  configuration read (`0x03`) / confirm (`0x04`), the security-key request
  (`0x13`) and confirm (`0x14`), and change-key (`0x15`), together with their
  payload shapes.
- **`UserKeyConfiguration.java`** — the two Configuration-Store "user keys"
  (`userkey0` = OTA upgrade behaviour, `userkey1` = OTA confirmation method),
  which clarified that those bytes are **configuration slots, not the access
  key**.

Static analysis gives names and shapes; it does not prove runtime behaviour.
That required observing the device.

## 3. Observed behaviour

### 3.1 Access-key format
The access key is encoded as 8 bytes, **right-aligned and left-padded with
`0xFF`**, truncated to the first 8 characters — read from the app and confirmed
on the wire (a `0x13` + padded key yields a `0x14 00` "accepted" confirm). See
`encode_key` and its tests.

### 3.2 The ~8-second window
A key behavioural property: for roughly **8 seconds after connecting**, the
driver answers read commands **without any authentication**. Diagnostics,
Configuration-Store and EEPROM reads all succeed in that window; if no valid
key is sent before it closes, the link drops. The "protection" is therefore a
**timer, not an access control** — the central point of
[SECURITY.md](SECURITY.md). It also shapes the tooling: long reads must be
chunked and resumed across reconnects.

### 3.3 Two read paths
Two independent read mechanisms exist, and both were mapped because the key
could plausibly have lived behind either:

- **EEPROM / memory banks** via the serial bridge: `03 bank addr len` →
  `04 len data…`. Only banks **3, 4, 7** respond (product code, serial number,
  diagnostics); the rest are silent, meaning *absent* rather than
  *empty-but-present*.
- **Configuration Store** via the OTA service: a request to `0x1018` returns a
  block as notifications on `0x1014`. A unit quirk matters here — the request's
  **offset is in 16-bit words, its length in bytes**.

### 3.4 Framing
Long `0x04` replies span several notifications. The first notification declares
the payload length in byte 1, so the full frame is `len + 2` bytes;
notifications are concatenated until that length is reached. This
`FrameReassembler` logic is unit-tested for the single-chunk, multi-chunk and
two-frames-in-one-chunk cases.

## 4. Where is the access key?

A recurring question was where the changeable, persistent access key is stored.
The readable surfaces were examined: the full Configuration Store contains the
BT address and the `userkey0/1` slots **but not the access key**, and the
readable EEPROM banks (3, 4, 7) do not contain it either.

Because the key is persistent and managed only through dedicated commands
(`0x13`/`0x15`) yet is invisible to both read paths, it most likely resides in
the CSR µEnergy **NVM Store** (writable, persistent, not exposed by `0x1018`
or `0x03`) or is checked only inside the firmware image. Confirming this would
require a **physical chip read** over the CSR SPI debug interface — outside the
scope of a radio-level analysis, and noted here as the honest boundary of what
RF observation can establish.

## 5. Dimming persistence

Dimming via `01 level` takes effect immediately but is **temporary**: the
driver returns to its configured output on disconnect. Attempts to make a dim
level persist through serial commands did not succeed. The evidence points to
persistent brightness being a **property of the Configuration Store** (the dim
profile / fade settings live there), not a serial command — so persisting a
level means rewriting CS bytes, a distinct and more delicate operation.

## 6. Configuration-Store write-back — not confirmed

Writing the Configuration Store back (for example to change the dim **fade
time** at CS byte offset `0x70`, a uint16 of milliseconds — `D0 07` = 2000 ms)
was **not confirmed to persist**: an early attempt only ever sent the 4-byte
read header to `0x1018` and never the block data. This library therefore
exposes CS write only as an explicitly **experimental, confirmation-gated**
`write_cs_block()`. The plausible on-wire form (header **plus** data) is
documented in [MEMORY-MAP.md](MEMORY-MAP.md) for proper testing.

## 7. The OTA path

Writing the OTA "current application" characteristic (`0x1013`) loads firmware.
A **valid** image is written and runs cleanly, but there is **no signature or
integrity check**, so an **invalid image permanently bricks** the driver (no
rollback). Combined with the unauthenticated window, a driver in range can be
bricked **without any key**. This is the most serious finding; its impact and
disclosure handling are in [SECURITY.md](SECURITY.md). For the reasons given
there, this repository documents the path but **does not ship a turnkey OTA
overwrite function**.

## 8. Tooling

- A **resume-capable dumper** that works within the 8-second window, saving
  progress after every successful read so an interruption loses nothing — now
  the `sirius-ctl dump` subcommand.
- The **frame reassembler**, kept as pure logic so it is unit-testable without
  a radio.
- Small **analysis helpers** (`ascii_view`, `printable_runs`) for inspecting
  dumps.

## 9. Open questions

- A **physical chip read** would settle where the access key lives and allow
  static analysis of the firmware image.
- A verified **CS block-writer** with read-back would show whether settings
  such as persistent brightness can be written safely.
- Capturing the app's own **OTA upload sequence** would document the full,
  legitimate firmware-update handshake.
