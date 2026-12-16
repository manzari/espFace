"""Message codec for espFace protocol v1 (protocol/PROTOCOL.md)."""

from __future__ import annotations

import json
import math
from typing import Any

PROTOCOL_VERSION = 1
CLIENT_KIND = "hub"
MAX_C2D_BYTES = 2048

ERR_UNAUTHORIZED = 3
ERR_LOCKED = 4
ERR_BAD_PIN = 5
ERR_UNKNOWN_ID = 6
ERR_BAD_VALUE = 7
ERR_BUSY = 9
ERR_OTA = 10
ERR_ENCRYPTION_REQUIRED = 11


class MessageTooLarge(ValueError):
    """A C→D message exceeds the 2048 bytes a device accepts."""


def decode(text: str | bytes) -> dict[str, Any] | None:
    """Parse one device frame; None for anything that is not a JSON object with a string "t"."""
    try:
        msg = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(msg, dict) or not isinstance(msg.get("t"), str):
        return None
    return msg


def encode(msg: dict[str, Any]) -> str:
    """Serialize a C→D message as compact JSON and enforce the device's size limit."""
    text = json.dumps(msg, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    if len(text.encode("utf-8")) > MAX_C2D_BYTES:
        raise MessageTooLarge(f"{msg.get('t')} message exceeds {MAX_C2D_BYTES} bytes")
    return text


def hello(tok: str | None = None, kx: tuple[str, str] | None = None) -> dict[str, Any]:
    """C→D hello; `kx` is (method, first handshake message as hex) for the encrypted channel."""
    msg: dict[str, Any] = {"t": "hello", "v": PROTOCOL_VERSION, "client": CLIENT_KIND}
    if tok:
        msg["tok"] = tok
    if kx is not None:
        msg["kx"] = {"m": kx[0], "d": kx[1]}
    return msg


def auth(mac: str) -> dict[str, Any]:
    return {"t": "auth", "mac": mac}


def time_msg(unix: int, tz: int) -> dict[str, Any]:
    return {"t": "time", "unix": int(unix), "tz": int(tz)}


def page_all() -> dict[str, Any]:
    return {"t": "page", "all": True}


def set_value(widget_id: str, value: Any) -> dict[str, Any]:
    return {"t": "set", "id": widget_id, "v": normalize_number(value)}


def ev(widget_id: str, value: int | str | None = None) -> dict[str, Any]:
    msg: dict[str, Any] = {"t": "ev", "id": widget_id}
    if value is not None:
        msg["v"] = value
    return msg


def sys(cmd: str, **extra: Any) -> dict[str, Any]:
    return {"t": "sys", "cmd": cmd, **extra}


def dlg_answer(dialog_id: str, ok: bool, value: str | None = None) -> dict[str, Any]:
    """C→D answer to a dialog; `v` only for a prompt confirmed with ok."""
    msg: dict[str, Any] = {"t": "dlg", "id": dialog_id, "ok": bool(ok)}
    if ok and value is not None:
        msg["v"] = value
    return msg


def normalize_number(value: Any) -> Any:
    """Send integral floats as JSON integers, like a JavaScript client would."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def is_number(value: Any) -> bool:
    """True for finite JSON numbers (bool is not a number here)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)
