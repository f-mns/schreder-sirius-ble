# Hardware & platform

## The chip: CSR101x on the CSR µEnergy SDK

The BLE module is built on a **Qualcomm/CSR CSR101x** single-mode Bluetooth
Low Energy SoC (CSR1010 / CSR1011) — a 16-bit **XAP** core programmed with the
**CSR µEnergy SDK**. Recognising the platform early (from the GATT layout: a
`0x1016` OTA block plus a vendor UART service) is what made the rest of the
analysis tractable, because the µEnergy memory model is well known.

## One physical memory, four logical regions

A CSR µEnergy device keeps everything in a single external **EEPROM / SPI
flash**, divided into four logical regions:

| Region | What it holds | Reachable over the air? |
|---|---|---|
| **Application image** | the firmware itself | only via the OTA path (`0x1013`) |
| **Configuration Store (CS)** | key–value configuration (BT address, dim/fade profile, OTA user-keys …) | **read** via `0x1018`→`0x1014` |
| **NVM Store** | persistent application data (`Nvm_Read`/`Nvm_Write`) | **not** via the CS or EEPROM read paths |
| **Vendor memory banks** | vendor-specific data (product code, serial, diagnostics) | **read** via serial `0x03` |

Two consequences matter for this project:

1. The **access key** is persistent but invisible to both over-the-air read
   paths. That points at the **NVM Store** (or an in-firmware check) as its
   home — see the key hunt in [REVERSE-ENGINEERING.md](REVERSE-ENGINEERING.md).
2. All four regions sit on the **same physical chip**, so a definitive answer
   about the key, or a firmware image for static analysis, would come from a
   **physical SPI/debug dump**, not from RF.

## Link-layer encryption vs. application access control

The manufacturer documents **AES-CCM**. That protects the **BLE link layer**
(pairing/bonding) — it is **not** an application-level access control and does
**not** close the unauthenticated-window issue: once connected within the
window, application reads and commands are accepted regardless. The two layers
are independent; conflating them is a common mistake when assessing such
devices.

## Product identifiers observed

| Field | Source | Example value |
|---|---|---|
| Advertised name | BLE advertisement | `SCHREDER BLE` |
| Product code | EEPROM bank 3 | `PISEA040X` |
| Serial number | EEPROM bank 4 | `M9A…` *(redacted example)* |
| Luminaire | product line | Schréder **Teceo S** |

Device-specific identifiers are redacted/parameterised in this public
repository; the tool reads them at runtime from whatever unit it is pointed at.
