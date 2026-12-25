"""
schreder_sirius -- a reverse-engineered control library + CLI for the
Schréder "SCHREDER BLE" / LGIT Sirius Bluetooth Low Energy street-light driver
(Teceo family, CSR101x / CSR uEnergy platform).

Keywords: Schreder, Schréder, Sirius, SCHREDER BLE, Teceo, LGIT, streetlight,
street light, luminaire, BLE, Bluetooth Low Energy, CSR1010, CSR1011, uEnergy,
reverse engineering, GATT, dimming.

Use only against devices you own or are explicitly authorised to test.
"""

from __future__ import annotations

from . import decode, protocol
from .client import DeviceInfo, SiriusClient
from .protocol import ADVERTISED_NAME, Op
from .transport import SiriusSession, TransportError, scan

__version__ = "0.1.0"

__all__ = [
    "SiriusClient",
    "SiriusSession",
    "DeviceInfo",
    "TransportError",
    "scan",
    "protocol",
    "decode",
    "Op",
    "ADVERTISED_NAME",
    "__version__",
]
