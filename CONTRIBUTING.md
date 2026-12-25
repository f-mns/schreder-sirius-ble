# Contributing

Thanks for your interest. A few ground rules keep this project useful and
responsible.

## Scope & ethics

- Only contribute work done against devices **you own** or are **explicitly
  authorised** to test. Do not submit data captured from third-party / public
  infrastructure.
- This project documents a real vulnerability. We **do not** accept a
  turnkey OTA-overwrite / bricking tool, mass-scanning/targeting automation, or
  anything whose primary use is attacking devices someone doesn't own. Protocol
  facts, decoded fields, and owner-side control features are welcome.
- Redact device identifiers (MAC, serial) in anything public.

## Technical

- Keep the layering: `protocol` and `decode` stay **pure logic** (no I/O, no
  `bleak`), so they remain unit-testable without a radio. Radio code lives in
  `transport`.
- Add or update tests in `tests/` for any logic change: `pytest -q`.
- Prefer facts **confirmed on hardware**. Mark unconfirmed hypotheses clearly
  (as the docs already do for CS write-back).
- Persistent or risky operations must stay behind an explicit confirmation
  flag.

## Workflow

1. Fork and branch.
2. `pip install -e ".[dev]"` and make sure `pytest -q` is green.
3. Open a PR describing what you confirmed and how.
