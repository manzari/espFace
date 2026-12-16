"""A transport plus the optional encrypted channel: send and receive whole JSON messages."""

from __future__ import annotations

import asyncio
from typing import Any

from . import codec
from .enc import Channel
from .transport import Transport


class Link:
    """Plaintext until `channel` is set; then only records count and plaintext frames are ignored."""

    def __init__(self, transport: Transport) -> None:
        self.transport = transport
        self.channel: Channel | None = None
        self.h = ""
        self._lock = asyncio.Lock()

    async def send(self, msg: dict[str, Any]) -> None:
        text = codec.encode(msg)
        if self.channel is None:
            await self.transport.send(text)
            return
        async with self._lock:
            for rec in self.channel.seal_message(text.encode("utf-8")):
                await self.transport.send_bytes(rec)

    async def recv(self, timeout: float | None) -> dict[str, Any] | None:
        """The next decoded device message, or None for a frame that does not carry one."""
        frame = await self.transport.recv(timeout)
        if self.channel is None:
            return codec.decode(frame) if isinstance(frame, str) else None
        if not isinstance(frame, bytes):
            return None
        opened = self.channel.open(frame)
        return None if opened is None or opened.binary else codec.decode(opened.data)
