"""Transports: a JSON message per WebSocket text frame, a record per binary frame (PROTOCOL.md 2, 8.3)."""

from __future__ import annotations

import asyncio
import contextlib
from abc import ABC, abstractmethod

import aiohttp


class TransportClosed(ConnectionError):
    """The connection is gone."""


class Transport(ABC):
    """A message-framed connection to one device."""

    @abstractmethod
    async def connect(self) -> None:
        """Open the connection; raises on failure."""

    @abstractmethod
    async def send(self, text: str) -> None:
        """Send one message; raises TransportClosed when the connection is gone."""

    @abstractmethod
    async def send_bytes(self, data: bytes) -> None:
        """Send one binary frame (a record); raises TransportClosed when the connection is gone."""

    @abstractmethod
    async def recv(self, timeout: float | None) -> str | bytes:
        """Next text or binary frame, in order; raises TransportClosed, or TimeoutError after `timeout` s of silence."""

    @abstractmethod
    async def close(self) -> None:
        """Close the connection; safe to call more than once."""


def _netloc(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{port}"


def ws_url(host: str, port: int) -> str:
    return f"ws://{_netloc(host, port)}/ws"


def base_url(host: str, port: int) -> str:
    """The device page, which the web renderer resolves relative URLs against."""
    return f"http://{_netloc(host, port)}/"


class WsTransport(Transport):
    """aiohttp WebSocket. aiohttp answers the device's pings itself; a ping also restarts the recv timeout."""

    def __init__(self, session: aiohttp.ClientSession, url: str, connect_timeout: float = 10.0) -> None:
        self._session = session
        self._url = url
        self._connect_timeout = connect_timeout
        self._ws: aiohttp.ClientWebSocketResponse | None = None

    async def connect(self) -> None:
        try:
            async with asyncio.timeout(self._connect_timeout):
                self._ws = await self._session.ws_connect(
                    self._url,
                    autoping=True,
                    heartbeat=None,
                    max_msg_size=8 * 1024 * 1024,
                    timeout=aiohttp.ClientWSTimeout(ws_close=5.0),
                )
        except TimeoutError as err:
            raise TransportClosed("connect timed out") from err
        except (aiohttp.ClientError, OSError) as err:
            raise TransportClosed(str(err)) from err

    async def send(self, text: str) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise TransportClosed("not connected")
        try:
            await ws.send_str(text)
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as err:
            raise TransportClosed(str(err)) from err

    async def send_bytes(self, data: bytes) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise TransportClosed("not connected")
        try:
            await ws.send_bytes(data)
        except (aiohttp.ClientError, ConnectionError, RuntimeError) as err:
            raise TransportClosed(str(err)) from err

    async def recv(self, timeout: float | None) -> str | bytes:
        ws = self._ws
        if ws is None:
            raise TransportClosed("not connected")
        while True:
            try:
                msg = await ws.receive(timeout=timeout)
            except (aiohttp.ClientError, ConnectionError, RuntimeError) as err:
                raise TransportClosed(str(err)) from err
            if msg.type is aiohttp.WSMsgType.TEXT:
                return msg.data
            if msg.type is aiohttp.WSMsgType.BINARY:
                return bytes(msg.data)
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                raise TransportClosed(f"closed ({msg.type.name})")

    async def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None and not ws.closed:
            with contextlib.suppress(TimeoutError, aiohttp.ClientError, ConnectionError, RuntimeError):
                await asyncio.wait_for(ws.close(), 5.0)
