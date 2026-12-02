"""Constants for the espFace integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "espface"
MANUFACTURER = "espFace"

CONF_DEVICE_ID = "id"
CONF_NAME = "name"
CONF_TOKEN = "token"
CONF_PIN = "pin"

DEFAULT_PORT = 80
SETUP_TIMEOUT = 15.0
FLOW_TIMEOUT = 10.0
HOLD_RELEASE_S = 0.2

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
]
