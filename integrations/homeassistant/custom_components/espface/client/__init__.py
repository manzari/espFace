"""espFace protocol v1 client. Pure asyncio + aiohttp, no Home Assistant imports."""

from .auth import hmac_pin
from .backoff import backoff_delay
from .codec import MessageTooLarge, decode, encode, is_number
from .models import DeviceState, UiModel
from .session import (
    AuthStatus,
    ClientListener,
    ClientState,
    EspFaceClient,
    HandshakeResult,
    NotConnected,
    handshake,
    probe,
)
from .transport import Transport, TransportClosed, WsTransport, ws_url

__all__ = [
    "AuthStatus",
    "ClientListener",
    "ClientState",
    "DeviceState",
    "EspFaceClient",
    "HandshakeResult",
    "MessageTooLarge",
    "NotConnected",
    "Transport",
    "TransportClosed",
    "UiModel",
    "WsTransport",
    "backoff_delay",
    "decode",
    "encode",
    "handshake",
    "hmac_pin",
    "is_number",
    "probe",
    "ws_url",
]
