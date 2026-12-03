"""Session state machine and reconnect loop, mirroring web/src/session.ts (hello -> auth -> time -> traffic)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from . import codec
from .auth import hmac_pin
from .backoff import backoff_delay
from .codec import is_number
from .models import DeviceState, Dialog, OtaState, UiModel
from .transport import Transport, TransportClosed

_LOGGER = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT = 10.0
# The device pings every 20 s; aiohttp restarts the receive timeout on every frame, pings included.
# Transports with detects_loss (BLE) have no pings and no idle timeout.
IDLE_TIMEOUT = 50.0
INFO_INTERVAL = 60.0
# A device without `page all` answers err 6 right away; silence this long counts as support.
PAGE_ALL_SETTLE = 5.0
# The device pushes ota.progress at least every few seconds; this much silence fails the update.
OTA_IDLE_TIMEOUT = 60.0
DIALOG_CAP = 10
LOG_DEDUPE = 64
TOAST_LEVELS = ("info", "warn", "err")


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


class NoDialog(LookupError):
    """No open dialog matches the request."""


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

    def on_points(self, chart_id: str, series_id: str) -> None:
        """A `pts` message brought a newer point for this series (UiModel.charts)."""

    def on_toast(self, level: str, message: str) -> None:
        """A `toast`; level is info, warn or err."""

    def on_log(self, log_id: str | None, message: str, color: str | None) -> None:
        """A live `log` line (log_id None: device console). History replayed on connect is not reported."""

    def on_dialog(self, dialog: Dialog) -> None:
        """A dialog opened. A dialog that was already open before a reconnect is not reported again."""

    def on_dialog_closed(self, dialog: Dialog) -> None:
        """A known dialog was closed by the device, or turned out closed after a reconnect."""

    def on_ota(self, ota: OtaState | None) -> None:
        """Firmware update progress or result changed (EspFaceClient.ota)."""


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
        self.dialogs: dict[str, Dialog] = {}
        self.ota: OtaState | None = None
        self._transport: Transport | None = None
        self._stopping = False
        self._run_task: asyncio.Task[None] | None = None
        self._session_tasks: set[asyncio.Task[Any]] = set()
        self._settle: asyncio.TimerHandle | None = None
        self._ota_changed = asyncio.Event()
        # Replay window: from hello until the device answered `page all`; see _on_log and _end_replay.
        self._replaying = False
        self._upds = 0
        self._stale_dialogs: set[str] = set()
        self._log_seen: dict[str, deque[tuple[float, str]]] = {}

    @property
    def connected(self) -> bool:
        return self.state is ClientState.READY

    @property
    def transport(self) -> Transport | None:
        """The transport of the current connection attempt, if any."""
        return self._transport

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

    def open_dialog(self, dialog_id: str | None = None) -> Dialog | None:
        """The open dialog with this id, or the newest open one."""
        if dialog_id is None:
            return next(reversed(self.dialogs.values()), None)
        return self.dialogs.get(dialog_id)

    async def answer_dialog(self, ok: bool, value: str | None = None, dialog_id: str | None = None) -> Dialog:
        """Answer an open dialog. A confirmed prompt without value sends the dialog's default."""
        if not self.connected:
            raise NotConnected("device not connected")
        dialog = self.open_dialog(dialog_id)
        if dialog is None:
            raise NoDialog(dialog_id)
        text = None
        if dialog.kind == "prompt" and ok:
            text = value if value is not None else dialog.default or ""
        await self.send(codec.dlg_answer(dialog.id, ok, text))
        return dialog

    async def ota_url(self, url: str, idle_timeout: float = OTA_IDLE_TIMEOUT) -> OtaState:
        """Send `sys ota.url` and wait until the device reports the result; fails after `idle_timeout` s of silence."""
        self.ota = OtaState()
        self._ota_changed.clear()
        try:
            await self.sys("ota.url", url=url)
        except BaseException:
            self.ota = None
            raise
        self._notify(self.listener.on_ota, self.ota)
        while True:
            current = self.ota
            if current is None:
                return OtaState(done=True, ok=False, msg="aborted")
            if current.done:
                return current
            self._ota_changed.clear()
            try:
                await asyncio.wait_for(self._ota_changed.wait(), idle_timeout)
            except TimeoutError:
                self._set_ota(OtaState(pct=current.pct, done=True, ok=False, msg="timeout"))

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
        self._begin_replay()
        self._set_state(ClientState.READY)
        unix, tz = self._clock()
        await transport.send(codec.encode(codec.time_msg(unix, tz)))
        await transport.send(codec.encode(codec.page_all()))
        self._settle = asyncio.get_running_loop().call_later(self._page_all_settle, self._page_all_settled)
        if self.device.has_cap("info") and self._info_interval > 0:
            task = asyncio.create_task(self._poll_info(transport), name="espface info poll")
            self._session_tasks.add(task)
            task.add_done_callback(self._session_tasks.discard)
        idle = None if transport.detects_loss else self._idle_timeout
        while True:
            msg = codec.decode(await transport.recv(idle))
            if msg is not None:
                self._dispatch(msg)

    def _end_session(self) -> None:
        if self._settle is not None:
            self._settle.cancel()
            self._settle = None
        for task in list(self._session_tasks):
            task.cancel()
        self._session_tasks.clear()
        self._replaying = False
        if self.ota is not None and not self.ota.done:
            self._set_ota(OtaState(pct=self.ota.pct, done=True, ok=False, msg="connection lost"))

    async def _poll_info(self, transport: Transport) -> None:
        with contextlib.suppress(TransportClosed, codec.MessageTooLarge):
            while True:
                await transport.send(codec.encode(codec.sys("info")))
                await asyncio.sleep(self._info_interval)

    def _page_all_settled(self) -> None:
        self._settle = None
        self._end_replay()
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

    # ---- replay on connect ---------------------------------------------------
    # After hello the device sends ui, upd, its log history and the open dialogs, all before it reads
    # our `page all`. Its answer (a second upd, or err 6 from firmware 1.0.0) ends the replay window.

    def _begin_replay(self) -> None:
        self._replaying = True
        self._upds = 0
        self._stale_dialogs = set(self.dialogs)
        self._log_seen.clear()

    def _end_replay(self) -> None:
        if not self._replaying:
            return
        self._replaying = False
        stale, self._stale_dialogs = self._stale_dialogs, set()
        for did in stale:
            if (dialog := self.dialogs.pop(did, None)) is not None:
                self._notify(self.listener.on_dialog_closed, dialog)

    def _now_ms(self) -> float:
        return time.time() * 1000

    def _to_wall(self, ts: float) -> float:
        return self.device.clock.to_wall(ts, self._now_ms())

    # ---- dispatch -------------------------------------------------------------

    def _dispatch(self, msg: dict[str, Any]) -> None:
        """hello, auth and unknown types are ignored. Dialogs are reported, never answered on their own."""
        kind = msg["t"]
        if kind == "ui":
            if self.model.apply_ui(msg):
                self._notify(self.listener.on_ui)
        elif kind == "upd":
            self._upds += 1
            if self._upds >= 2:
                self._end_replay()
            if ids := self.model.apply_upd(msg):
                self._notify(self.listener.on_values, ids)
        elif kind == "prop":
            if (wid := self.model.apply_prop(msg)) is not None:
                self._notify(self.listener.on_prop, wid)
        elif kind == "pts":
            if (hit := self.model.apply_pts(msg, self._to_wall)) is not None:
                self._notify(self.listener.on_points, *hit)
        elif kind == "toast":
            self._on_toast(msg)
        elif kind == "log":
            self._on_log(msg)
        elif kind == "dlg":
            self._on_dlg(msg)
        elif kind == "sys":
            cmd = msg.get("cmd")
            if cmd == "info":
                self.device.apply_info(msg)
                self._notify(self.listener.on_info)
            elif isinstance(cmd, str) and cmd.startswith("ota"):
                self._on_ota(cmd, msg)
        elif kind == "err":
            self._on_err(msg)

    def _on_toast(self, msg: dict[str, Any]) -> None:
        text = msg.get("msg")
        if text is None or isinstance(text, (dict, list)):
            return
        level = msg.get("lvl")
        self._notify(self.listener.on_toast, level if level in TOAST_LEVELS else "info", str(text))

    def _on_log(self, msg: dict[str, Any]) -> None:
        text = msg.get("msg")
        if not isinstance(text, str):
            return
        log_id = msg.get("id") if isinstance(msg.get("id"), str) and msg.get("id") else None
        color = msg.get("c") if isinstance(msg.get("c"), str) and msg.get("c") else None
        ts = msg.get("ts")
        if is_number(ts):
            # History is stamped before the hello that opened this session (PROTOCOL.md 3.2).
            if self._replaying and self._to_wall(ts) <= self.device.hello_at:
                return
            if log_id is not None:
                # Same line twice, as a device that replays on rebuild sends it (store.ts onLog).
                seen = self._log_seen.setdefault(log_id, deque(maxlen=LOG_DEDUPE))
                if (ts, text) in seen:
                    return
                seen.append((ts, text))
        self._notify(self.listener.on_log, log_id, text, color)

    def _on_dlg(self, msg: dict[str, Any]) -> None:
        did = msg.get("id")
        if not isinstance(did, str) or not did:
            return
        if msg.get("close"):
            self._stale_dialogs.discard(did)
            if (closed := self.dialogs.pop(did, None)) is not None:
                self._notify(self.listener.on_dialog_closed, closed)
            return
        kind = msg.get("kind")
        if kind not in ("confirm", "prompt"):
            return
        title, default, timeout = msg.get("title"), msg.get("def"), msg.get("timeout")
        dialog = Dialog(
            id=did,
            kind=kind,
            message=msg["msg"] if isinstance(msg.get("msg"), str) else "",
            title=title if isinstance(title, str) and title else None,
            default=default if isinstance(default, str) else None,
            timeout=int(timeout) if is_number(timeout) and timeout >= 0 else 60,
        )
        if (old := self.dialogs.get(did)) is not None:
            if did not in self._stale_dialogs:
                return
            self._stale_dialogs.discard(did)
            if old.same_as(dialog):
                self.dialogs[did] = dialog
                return
            del self.dialogs[did]
            self._notify(self.listener.on_dialog_closed, old)
        while len(self.dialogs) >= DIALOG_CAP:
            self.dialogs.pop(next(iter(self.dialogs)))
        self.dialogs[did] = dialog
        self._notify(self.listener.on_dialog, dialog)

    def _on_ota(self, cmd: str, msg: dict[str, Any]) -> None:
        """Mirrors store.ts onSys for ota.*; ota.url answers with ok before the download starts."""
        prev = self.ota.pct if self.ota is not None else 0
        text = msg.get("msg") if isinstance(msg.get("msg"), str) else None
        if cmd == "ota.progress":
            pct = msg.get("pct")
            self._set_ota(OtaState(pct=max(0, min(100, int(pct))) if is_number(pct) else 0))
        elif cmd == "ota.done":
            ok = bool(msg.get("ok"))
            self._set_ota(OtaState(pct=100 if ok else prev, done=True, ok=ok, msg=text))
        elif cmd in ("ota.begin", "ota.url"):
            self._set_ota(OtaState(done=True, ok=False, msg=text) if msg.get("ok") is False else OtaState())
        elif cmd == "ota.abort":
            self._set_ota(None)

    def _set_ota(self, ota: OtaState | None) -> None:
        self.ota = ota
        self._ota_changed.set()
        self._notify(self.listener.on_ota, ota)

    def _on_err(self, msg: dict[str, Any]) -> None:
        code, ref = msg.get("code"), msg.get("ref")
        if code == codec.ERR_UNKNOWN_ID and ref == "page":
            self._end_replay()
            self._set_page_all(False)
        elif code == codec.ERR_BAD_VALUE and ref == "set":
            _LOGGER.warning("device %s rejected a value: %s", self.device.device_id, msg.get("msg", "bad value"))
        elif code == codec.ERR_OTA or (isinstance(ref, str) and ref.startswith("ota")):
            prev = self.ota.pct if self.ota is not None else 0
            text = msg.get("msg") if isinstance(msg.get("msg"), str) else None
            self._set_ota(OtaState(pct=prev, done=True, ok=False, msg=text or f"error {code}"))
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
