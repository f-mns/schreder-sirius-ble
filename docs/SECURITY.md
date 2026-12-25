# Security analysis & responsible disclosure

This document summarises the security findings from a black-/grey-box analysis
of the Schréder **`SCHREDER BLE`** / Sirius BLE driver (Teceo S), performed on
a Teceo-series driver unit in a controlled setting. It is written in the spirit
of coordinated disclosure: understand the weakness, describe the impact, and
help the vendor fix it — not to provide an attack kit.

**Product status:** the vendor has indicated the affected product is
**End of Life (EoL)**.

---

## Findings at a glance

| ID | Weakness | Impact | Severity (authors' estimate) |
|---|---|---|---|
| **V1** | Unauthenticated full access during a ~8 s window after connect | read diagnostics / configuration / identifiers; temporary control | **High** |
| **V2** | Unauthenticated OTA overwrite with no signature / integrity check | **permanent bricking** of the driver (denial of service) | **Critical** |

---

## V1 — Unauthenticated access window

After a BLE connection is established, the driver accepts commands for about
**8 seconds without requiring a valid access key**. Within that window an
in-range device can:

- read diagnostics, product code and serial number,
- read the Configuration Store and the readable EEPROM banks,
- set the brightness temporarily.

If no key is sent before the window closes, the link drops and pairing must be
repeated. The mechanism is therefore a **timing gate, not access control**:
read access to operating and identification data needs **no authentication at
all**. Note that the BLE link-layer **AES-CCM** encryption the vendor documents
does **not** address this — it protects the link, not application-level access.

---

## V2 — Unauthenticated, unsigned OTA overwrite (critical)

The OTA "current application" characteristic (`0x1013`) accepts firmware writes
with **no signature or integrity verification**:

- A **valid** firmware image is written and runs cleanly (confirmed on a bench
  device).
- An **invalid or malicious** image leaves the driver in a **non-operational
  state** — there is **no rollback and no integrity check**, so the device is
  **permanently bricked**.
- Because this is reachable **without a key** (V1), an attacker in radio range
  can brick drivers deliberately.

**Impact:** wide-area, remote denial of service against street lighting, on
units that are typically mounted high and expensive to service in the field.
This is the most serious finding of the analysis.

### Why this repository does not ship an OTA overwrite tool

The only realistic third-party use of the *write* path against infrastructure
someone doesn't own is bricking it — there is no public, signed, legitimate
firmware image to flash. Shipping a turnkey, SEO-discoverable "overwrite the
firmware" function in a public repository would lower the bar for exactly that
abuse while adding no constructive capability. So this project:

- **implements** the read-only OTA **version** read (`0x1011`), and
- **documents** the write/brick path fully (here and in
  [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md)),
- but **does not** provide an executable firmware-overwrite command.

Device owners legitimately updating their own fittings should use the vendor's
own tooling.

---

## Other observations

- **Temporary-dim bug (functional, not security):** brightness set via `0x01`
  is not persisted and reverts after disconnect — a sign of missing
  state/persistence validation rather than a vulnerability.
- **No device individualisation:** every unit advertises the identical name
  `SCHREDER BLE`, which makes affected devices trivial to enumerate.

---

## Recommendations to the manufacturer

1. **Secure OTA (highest priority):** verify firmware signature/integrity;
   reject unsigned or corrupt images; provide rollback.
2. **Authenticate before access:** remove the unauthenticated 8-second window;
   require key verification *before* any read or write command.
3. **Protect the OTA characteristic** (`0x1013`) against unintended or
   unauthorised writes.
4. If no further firmware updates are planned (EoL): document a way to disable
   the OTA path or to require a mandatory key.

---

## Disclosure stance

Publication of technical detail here is limited to what is needed to understand
and remediate the issues; lower-level captures are available to the vendor on
request. If you are a Schréder representative, please open a security contact
via an issue (without sensitive detail) and we will follow up privately.

*This document reflects the authors' good-faith findings and estimates; it is
not a formal CVE or a vendor advisory.*
