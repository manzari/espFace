"""PIN authentication (PROTOCOL.md 3.1)."""

from __future__ import annotations

import hashlib
import hmac


def hmac_pin(pin: str, nonce_hex: str, device_id: str, h: str = "") -> str:
    """HMAC-SHA256 with the PIN as key over nonce_hex + device_id (+ the handshake hash h in an encrypted session)."""
    return hmac.new(pin.encode("utf-8"), (nonce_hex + device_id + h).encode("utf-8"), hashlib.sha256).hexdigest()
