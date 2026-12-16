"""espFace protocol v1 client. Pure asyncio + aiohttp, no Home Assistant imports."""

from .auth import hmac_pin
from .backoff import backoff_delay
from .codec import MessageTooLarge, decode, encode, is_number
from .enc import Channel, Initiator, Keys, initiate, psk_of
from .link import Link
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
    "AuthStatus",
    "Channel",
    "ClientListener",
    "ClientState",
    "DeviceClock",
    "DeviceState",
    "Dialog",
    "EspFaceClient",
    "HandshakeResult",
    "Initiator",
    "Keys",
    "Link",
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
    "initiate",
    "is_number",
    "pick_release",
    "probe",
    "psk_of",
    "release_url",
    "resolve_src",
    "valid_repo",
    "ws_url",
]
