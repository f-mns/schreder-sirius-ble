# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/); this project uses semantic
versioning.

## [0.1.0] — 2026-12-25

Initial public release. Consolidates a scattered set of research scripts into a
single library + CLI, with a full reverse-engineering write-up.

### Added
- `schreder_sirius` package:
  - `protocol` — pure-logic opcode builders/parsers, access-key encoding, BLE
    notification reassembly, analysis helpers.
  - `decode` — Configuration-Store and EEPROM-bank field decoding.
  - `transport` — the sole `bleak`-dependent layer: scanning, pairing, sessions,
    notification routing, the ~8-second window.
  - `client` — high-level `SiriusClient` "remote control" API.
  - `cli` — the `sirius-ctl` command (`scan`, `info`, `read-bank`, `read-cs`,
    `dim`, `auth-test`, `change-key`, `ota-version`, resume-capable `dump`).
- Documentation set: protocol reference, reverse-engineering story, hardware /
  platform notes, memory map, and a security + responsible-disclosure write-up.
- Hardware-free unit tests (32) covering protocol, framing and decoding.
- Anonymised example dump.

### Security / policy
- OTA firmware **version read** (`0x1011`) is implemented; the OTA **write**
  (brick) path is documented but intentionally **not** shipped as a runnable
  function. See `docs/SECURITY.md`.
- Persistent operations (`change-key`, experimental `write_cs_block`) are gated
  behind explicit confirmation.
- All device identifiers are parameterised / redacted for public release.
