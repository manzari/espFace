"""`src` of image and stream widgets, resolved like the web renderer does from the device page."""

from __future__ import annotations

import base64
import binascii
from typing import Any
from urllib.parse import unquote_to_bytes, urljoin, urlsplit

from .transport import base_url


def resolve_src(host: str | None, port: int | None, src: Any) -> str | None:
    """Absolute http(s) URL or data URL; relative paths resolve against http://host:port/, and without a host
    (a Bluetooth device) not at all. None for anything else."""
    if not isinstance(src, str) or not src.strip():
        return None
    src = src.strip()
    if src[:5].lower() == "data:":
        return src
    url = urljoin(base_url(host, port), src) if host and port else src
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme in ("http", "https") and parts.netloc else None


def decode_data_url(url: str) -> tuple[str, bytes] | None:
    """(media type, bytes) of a `data:` URL, or None when it is malformed."""
    if url[:5].lower() != "data:" or "," not in url:
        return None
    meta, _, data = url[5:].partition(",")
    params = meta.split(";")
    media = params[0].strip().lower() or "text/plain"
    try:
        if "base64" in (p.strip().lower() for p in params[1:]):
            return media, base64.b64decode(unquote_to_bytes(data), validate=False)
        return media, unquote_to_bytes(data)
    except (ValueError, binascii.Error):
        return None
