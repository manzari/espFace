"""Constants for the espFace integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "espface"
MANUFACTURER = "espFace"

CONF_DEVICE_ID = "id"
CONF_NAME = "name"
CONF_TOKEN = "token"
CONF_PIN = "pin"
# "ws" or "ble"; entries without the key are WebSocket entries.
CONF_TRANSPORT = "transport"
TRANSPORT_WS = "ws"
TRANSPORT_BLE = "ble"

DEFAULT_PORT = 80
SETUP_TIMEOUT = 15.0
# Bluetooth: a connect may take several attempts, and a big `ui` at a small MTU takes a while.
BLE_SETUP_TIMEOUT = 60.0
FLOW_TIMEOUT = 10.0
FLOW_BLE_CONNECT_TIMEOUT = 30.0
HOLD_RELEASE_S = 0.2
# Chart series sensors write their state at most this often.
CHART_MIN_INTERVAL_S = 1.0
# Toast and log events per entity: bursts up to EVENT_BURST, then EVENT_RATE per second; the rest is dropped.
EVENT_BURST = 10
EVENT_RATE = 1.0
# Firmware update entity: GitHub release check interval and request timeout.
RELEASE_INTERVAL_S = 6 * 3600
RELEASE_TIMEOUT_S = 15.0

SERVICE_ANSWER_DIALOG = "answer_dialog"
ATTR_OK = "ok"
ATTR_VALUE = "value"
ATTR_DIALOG_ID = "dialog_id"

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.DATE,
    Platform.DATETIME,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.TIME,
    Platform.UPDATE,
]
