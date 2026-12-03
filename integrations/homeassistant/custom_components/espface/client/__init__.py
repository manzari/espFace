"""espFace protocol v1 client. Pure asyncio + aiohttp (WebSocket) and bleak (Bluetooth LE), no Home Assistant imports."""

from .auth import hmac_pin
from .backoff import backoff_delay
from .ble import SERVICE_UUID as BLE_SERVICE_UUID
from .ble import BleLink, BleTransport, parse_ble_info, read_ble_info
from .codec import MessageTooLarge, decode, encode, is_number
from .media import decode_data_url, resolve_src
from .models import DeviceClock, DeviceState, Dialog, OtaState, UiModel
from .release import Release, compare_versions, pick_release, release_url, valid_repo
from .session import (
    AuthStatus,
    ClientListener,
    ClientState,
    EspFaceClient,
    HandshakeResult,
    NoDialog,
    NotConnected,
    handshake,
    probe,
)
from .transport import Transport, TransportClosed, WsTransport, base_url, ws_url

__all__ = [
    "BLE_SERVICE_UUID",
    "AuthStatus",
    "BleLink",
    "BleTransport",
    "ClientListener",
    "ClientState",
    "DeviceClock",
    "DeviceState",
    "Dialog",
    "EspFaceClient",
    "HandshakeResult",
    "MessageTooLarge",
    "NoDialog",
    "NotConnected",
    "OtaState",
    "Release",
    "Transport",
    "TransportClosed",
    "UiModel",
    "WsTransport",
    "backoff_delay",
    "base_url",
    "compare_versions",
    "decode",
    "decode_data_url",
    "encode",
    "handshake",
    "hmac_pin",
    "is_number",
    "parse_ble_info",
    "pick_release",
    "probe",
    "read_ble_info",
    "release_url",
    "resolve_src",
    "valid_repo",
    "ws_url",
]
