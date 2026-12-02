"""Session state machine and reconnect loop, mirroring web/src/session.ts (hello -> auth -> time -> traffic)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from . import codec
from .auth import hmac_pin
from .backoff import backoff_delay
from .models import DeviceState, UiModel
from .transport import Transport, TransportClosed

_LOGGER = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT = 10.0
# The device pings every 20 s; aiohttp restarts the receive timeout on every frame, pings included.
IDLE_TIMEOUT = 50.0
INFO_INTERVAL = 60.0
# A device without `page all` answers err 6 right away; silence this long counts as support.
PAGE_ALL_SETTLE = 5.0


class AuthStatus(StrEnum):
    OK = "ok"
    PIN_REQUIRED = "pin_required"
    BAD_PIN = "bad_pin"
    LOCKED = "locked"
    BUSY = "busy"
    UNSUPPORTED = "unsupported"


@dataclass
class HandshakeResult:
    status: AuthStatus
    hello: dict[str, Any] | None = None
    token: str | None = None
    left: int | None = None
    lock: int | None = None
    token_rejected: bool = False


class ClientState(StrEnum):
    CONNECTING = "connecting"
    READY = "ready"
    OFFLINE = "offline"
    AUTH_FAILED = "auth_failed"
    STOPPED = "stopped"


class NotConnected(ConnectionError):
    """No authenticated session to send on."""


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


async def handshake(
    transport: Transport, *, token: str | None = None, pin: str | None = None, timeout: float = HANDSHAKE_TIMEOUT
) -> HandshakeResult:
    """hello, then auth when the device wants a PIN and one is given. Leaves the transport open."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    hello: dict[str, Any] | None = None
    offered = token
    rejected = False
    pin_sent = False
    retried = False
    await transport.send(codec.encode(codec.hello(token)))
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError("handshake timed out")
        msg = codec.decode(await transport.recv(remaining))
        if msg is None:
            continue
        kind = msg["t"]
        if kind == "hello":
            hello = msg
            version = _int(msg.get("v"))
            if version is not None and version > codec.PROTOCOL_VERSION:
                return HandshakeResult(AuthStatus.UNSUPPORTED, hello)
            if msg.get("ok") is True:
                tok = offered if msg.get("auth") == "pin" else None
                return HandshakeResult(AuthStatus.OK, hello, token=tok)
            rejected = rejected or bool(offered)
            offered = None
            lock = _int(msg.get("lock"))
            if lock:
                return HandshakeResult(AuthStatus.LOCKED, hello, lock=lock, token_rejected=rejected)
            nonce = msg.get("nonce")
            if pin is None or not isinstance(nonce, str) or not isinstance(msg.get("id"), str):
                return HandshakeResult(AuthStatus.PIN_REQUIRED, hello, token_rejected=rejected)
            await transport.send(codec.encode(codec.auth(hmac_pin(pin, nonce, msg["id"]))))
            pin_sent = True
        elif kind == "auth" and pin_sent:
            if msg.get("ok") is True:
                tok = msg.get("tok")
                return HandshakeResult(AuthStatus.OK, hello, token=tok if isinstance(tok, str) else None)
            lock = _int(msg.get("lock"))
            if lock:
                return HandshakeResult(AuthStatus.LOCKED, hello, lock=lock, token_rejected=rejected)
            return HandshakeResult(AuthStatus.BAD_PIN, hello, left=_int(msg.get("left")), token_rejected=rejected)
        elif kind == "err":
            code, ref = msg.get("code"), msg.get("ref")
            if code == codec.ERR_BUSY:
                return HandshakeResult(AuthStatus.BUSY, hello)
            if ref == "auth" and pin_sent:
                # err 5 without an auth reply (flaky device): retry the same PIN once with a fresh nonce.
                if code == codec.ERR_BAD_PIN and not retried:
                    retried = True
                    pin_sent = False
                    await transport.send(codec.encode(codec.hello()))
                    continue
                if code == codec.ERR_LOCKED:
                    return HandshakeResult(AuthStatus.LOCKED, hello, token_rejected=rejected)
                return HandshakeResult(AuthStatus.BAD_PIN, hello, token_rejected=rejected)
            if code == codec.ERR_UNAUTHORIZED and ref == "hello":
                raise TransportClosed("device closed the unauthenticated session")


async def probe(
    transport: Transport, *, token: str | None = None, pin: str | None = None, timeout: float = HANDSHAKE_TIMEOUT
) -> HandshakeResult:
    """Short-lived connection for setup: connect, hello, auth if needed, close."""
    try:
        await transport.connect()
        return await handshake(transport, token=token, pin=pin, timeout=timeout)
    finally:
        await transport.close()


class ClientListener:
    """Callbacks from EspFaceClient, all called from the event loop. Override what you need."""

    def on_state(self, state: ClientState) -> None:
        """Connection state changed."""

    def on_hello(self, hello: dict[str, Any]) -> None:
        """The device sent hello; DeviceState is updated."""

    def on_ui(self) -> None:
        """A `ui` message replaced the widget list."""

    def on_values(self, ids: list[str]) -> None:
        """An `upd` changed these widget values."""

    def on_prop(self, widget_id: str) -> None:
        """A `prop` message changed this widget."""

    def on_info(self) -> None:
        """A `sys info` reply arrived."""

    def on_page_all(self, supported: bool) -> None:
        """Whether the device delivers values of every page (False: firmware 1.0.0)."""

    def on_auth_failed(self, result: HandshakeResult) -> None:
        """The stored token was rejected; the loop has stopped."""


def local_clock() -> tuple[int, int]:
    now = time.time()
    return int(now), time.localtime(now).tm_gmtoff // 60


class EspFaceClient:
    """Keeps one authenticated session to a device alive and mirrors its UI model."""

    def __init__(
        self,
        transport_factory: Callable[[], Transport],
        *,
        token: str | None = None,
        listener: ClientListener | None = None,
        clock: Callable[[], tuple[int, int]] = local_clock,
        backoff: Callable[[int], float] | None = None,
        handshake_timeout: float | None = None,
        idle_timeout: float | None = None,
        info_interval: float | None = None,
        page_all_settle: float | None = None,
    ) -> None:
        self._factory = transport_factory
        self.token = token
        self.listener = listener or ClientListener()
        self._clock = clock
        self._backoff = backoff
        self._handshake_timeout = HANDSHAKE_TIMEOUT if handshake_timeout is None else handshake_timeout
        self._idle_timeout = IDLE_TIMEOUT if idle_timeout is None else idle_timeout
        self._info_interval = INFO_INTERVAL if info_interval is None else info_interval
        self._page_all_settle = PAGE_ALL_SETTLE if page_all_settle is None else page_all_settle
        self.model = UiModel()
        self.device = DeviceState()
        self.state = ClientState.OFFLINE
        self.page_all: bool | None = None
        self.sessions = 0
        self.last_auth: HandshakeResult | None = None
        self._transport: Transport | None = None
        self._stopping = False
        self._run_task: asyncio.Task[None] | None = None
        self._session_tasks: set[asyncio.Task[Any]] = set()
        self._settle: asyncio.TimerHandle | None = None

    @property
    def connected(self) -> bool:
        return self.state is ClientState.READY

    async def run(self) -> None:
        """Connect, authenticate with the stored token and reconnect with backoff until stopped."""
        self._run_task = asyncio.current_task()
        attempt = 0
        try:
            while not self._stopping:
                authed, failed = await self._session_once()
                if self._stopping:
                    break
                if failed is not None:
                    self._set_state(ClientState.AUTH_FAILED)
                    self._notify(self.listener.on_auth_failed, failed)
                    return
                self._set_state(ClientState.OFFLINE)
                if authed:
                    attempt = 0
                delay = (self._backoff or backoff_delay)(attempt)
                attempt += 1
                _LOGGER.debug("reconnecting in %.1f s", delay)
                await asyncio.sleep(delay)
        finally:
            if self.state is not ClientState.AUTH_FAILED:
                self._set_state(ClientState.STOPPED)

    async def stop(self) -> None:
        self._stopping = True
        task, self._run_task = self._run_task, None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        transport, self._transport = self._transport, None
        if transport is not None:
            await transport.close()

    async def send(self, msg: dict[str, Any]) -> None:
        transport = self._transport
        if transport is None or self.state is not ClientState.READY:
            raise NotConnected("device not connected")
        await transport.send(codec.encode(msg))

    async def set(self, widget_id: str, value: Any) -> None:
        await self.send(codec.set_value(widget_id, value))

    async def ev(self, widget_id: str, value: int | str | None = None) -> None:
        await self.send(codec.ev(widget_id, value))

    async def sys(self, cmd: str, **extra: Any) -> None:
        await self.send(codec.sys(cmd, **extra))

    # ---- one connection -------------------------------------------------

    async def _session_once(self) -> tuple[bool, HandshakeResult | None]:
        transport = self._factory()
        self._transport = transport
        self._set_state(ClientState.CONNECTING)
        authed = False
        try:
            await transport.connect()
            result = await handshake(transport, token=self.token, timeout=self._handshake_timeout)
            self.last_auth = result
            if result.hello is not None:
                self.device.apply_hello(result.hello)
                self._notify(self.listener.on_hello, result.hello)
            if result.status is AuthStatus.OK:
                authed = True
                await self._traffic(transport)
            elif result.status in (AuthStatus.PIN_REQUIRED, AuthStatus.LOCKED, AuthStatus.BAD_PIN):
                return False, result
            elif result.status is AuthStatus.UNSUPPORTED:
                _LOGGER.warning(
                    "device speaks protocol v%s, this client v%s", result.hello and result.hello.get("v"), codec.PROTOCOL_VERSION
                )
            else:
                _LOGGER.debug("device busy (too many clients)")
        except TimeoutError:
            _LOGGER.debug("device silent for too long, reconnecting")
        except (TransportClosed, OSError) as err:
            _LOGGER.debug("connection lost: %s", err)
        except Exception:
            _LOGGER.exception("espFace session failed, reconnecting")
        finally:
            self._end_session()
            self._transport = None
            await transport.close()
        return authed, None

    async def _traffic(self, transport: Transport) -> None:
        self.sessions += 1
        self.page_all = None
        self._set_state(ClientState.READY)
        unix, tz = self._clock()
        await transport.send(codec.encode(codec.time_msg(unix, tz)))
        await transport.send(codec.encode(codec.page_all()))
        self._settle = asyncio.get_running_loop().call_later(self._page_all_settle, self._page_all_settled)
        if self.device.has_cap("info") and self._info_interval > 0:
            task = asyncio.create_task(self._poll_info(transport), name="espface info poll")
            self._session_tasks.add(task)
            task.add_done_callback(self._session_tasks.discard)
        while True:
            msg = codec.decode(await transport.recv(self._idle_timeout))
            if msg is not None:
                self._dispatch(msg)

    def _end_session(self) -> None:
        if self._settle is not None:
            self._settle.cancel()
            self._settle = None
        for task in list(self._session_tasks):
            task.cancel()
        self._session_tasks.clear()

    async def _poll_info(self, transport: Transport) -> None:
        with contextlib.suppress(TransportClosed, codec.MessageTooLarge):
            while True:
                await transport.send(codec.encode(codec.sys("info")))
                await asyncio.sleep(self._info_interval)

    def _page_all_settled(self) -> None:
        self._settle = None
        if self.page_all is None:
            self._set_page_all(True)

    def _set_page_all(self, supported: bool) -> None:
        if self._settle is not None and not supported:
            self._settle.cancel()
            self._settle = None
        if self.page_all is supported:
            return
        self.page_all = supported
        self._notify(self.listener.on_page_all, supported)

    def _dispatch(self, msg: dict[str, Any]) -> None:
        """hello, auth, dlg, toast, log, pts and unknown types are ignored; dialogs are never answered."""
        kind = msg["t"]
        if kind == "ui":
            if self.model.apply_ui(msg):
                self._notify(self.listener.on_ui)
        elif kind == "upd":
            if ids := self.model.apply_upd(msg):
                self._notify(self.listener.on_values, ids)
        elif kind == "prop":
            if (wid := self.model.apply_prop(msg)) is not None:
                self._notify(self.listener.on_prop, wid)
        elif kind == "sys":
            if msg.get("cmd") == "info":
                self.device.apply_info(msg)
                self._notify(self.listener.on_info)
        elif kind == "err":
            self._on_err(msg)

    def _on_err(self, msg: dict[str, Any]) -> None:
        code, ref = msg.get("code"), msg.get("ref")
        if code == codec.ERR_UNKNOWN_ID and ref == "page":
            self._set_page_all(False)
        elif code == codec.ERR_BAD_VALUE and ref == "set":
            _LOGGER.warning("device %s rejected a value: %s", self.device.device_id, msg.get("msg", "bad value"))
        else:
            _LOGGER.debug("device error %s (%s): %s", code, ref, msg.get("msg"))

    def _set_state(self, state: ClientState) -> None:
        if state is self.state:
            return
        self.state = state
        self._notify(self.listener.on_state, state)

    @staticmethod
    def _notify(fn: Callable[..., None], *args: Any) -> None:
        try:
            fn(*args)
        except Exception:
            _LOGGER.exception("espFace listener failed")
