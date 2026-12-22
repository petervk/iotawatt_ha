"""Constants for the IoTaWatt integration."""

import json

import httpx2

DOMAIN = "iotawatt"
VOLT_AMPERE_REACTIVE_HOURS = "VARh"

# Fork change: UnicodeDecodeError is an answer with bytes that are not text
# (see docs/fixes.md).
CONNECTION_ERRORS = (
    KeyError,
    json.JSONDecodeError,
    UnicodeDecodeError,
    httpx2.HTTPError,
)
