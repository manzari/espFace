"""In-memory device for tests: speaks protocol v1 at message level, like tools/fake-device."""

from __future__ import annotations

import asyncio
import json
import secrets
from typing import Any

from custom_components.espface.client import Channel, Transport, TransportClosed, hmac_pin
from custom_components.espface.client.enc import Symmetric, psk_of, random_key, x25519, x25519_public

_CLOSE = object()

DEFAULT_WIDGETS: list[dict[str, Any]] = [
    {"id": "main", "ty": "page", "lbl": "Main"},
    {"id": "setup", "ty": "page", "lbl": "Setup"},
    {"id": "temp", "ty": "gauge", "lbl": "Temperature", "min": 0, "max": 120, "unit": "°C", "ro": True},
    {"id": "pump", "ty": "switch", "lbl": "Pump"},
    {"id": "target", "ty": "slider", "lbl": "Target", "min": 20, "max": 90, "step": 1, "unit": "°C"},
    {"id": "mode", "ty": "select", "lbl": "Mode", "opts": ["Off", "Auto", "Manual"]},
    {"id": "name", "ty": "text", "lbl": "Name", "maxlen": 32, "page": "setup"},
]
DEFAULT_VALUES: dict[str, Any] = {"temp": 42.5, "pump": False, "target": 60, "mode": 1, "name": "Boiler"}
INFO = {
    "chip": "ESP32-S3",
    "fw": "1.0.0",
    "rr": "power",
    "heap": 200000,
    "heapmin": 180000,
    "ip": "192.168.1.50",
    "ssid": "Home",
    "rssi": -58,
    "mac": "aa:bb:cc:dd:ee:ff",
    "clients": 1,
}


def respond(method: str, msg1: bytes, psk: bytes | None = None) -> tuple[bytes, Channel, str] | None:
    """Device side of the handshake: (msg2, channel, h) or None when msg1 does not verify."""
    s = Symmetric(method)
    if len(msg1) != (48 if s.psk else 32):
        return None
    if psk is not None:
        s.mix_key_and_hash(psk)
    re = msg1[:32]
    s.ephemeral(re)
    if not s.open(msg1[32:]):
        return None
    e = random_key()
    pub = x25519_public(e)
    s.ephemeral(pub)
    dh = x25519(e, re)
    if dh == bytes(32):
        return None
    s.mix_key(dh)
    msg2 = pub + s.seal()
    keys = s.split()
    return msg2, Channel(keys.d2c, keys.c2d), keys.h


class FakeDevice:
    def __init__(
        self,
        *,
        pin: str | None = None,
        device_id: str = "a1b2c3",
        name: str = "Fake boiler",
        widgets: list[dict[str, Any]] | None = None,
        values: dict[str, Any] | None = None,
        caps: list[str] | None = None,
        page_all: bool = True,
        max_clients: int = 4,
        flaky_auth: bool = False,
        version: int = 1,
        fw: str = "1.0.0",
        enc: bool = False,
        require_enc: bool = False,
    ) -> None:
        self.pin = pin
        self.enc = enc or require_enc
        self.require_enc = require_enc
        self.id = device_id
        self.name = name
        self.widgets = [dict(w) for w in (DEFAULT_WIDGETS if widgets is None else widgets)]
        self.values = dict(DEFAULT_VALUES if values is None else values)
        self.caps = ["chart"] if caps is None else caps
        self.page_all = page_all
        self.max_clients = max_clients
        self.flaky_auth = flaky_auth
        self.version = version
        self.fw = fw
        self.rev = 1
        self.up_ms = 5000
        self.info = dict(INFO)
        self.tokens: set[str] = set()
        self.failed = 0
        self.locked_for = 0
        self.flaked = False
        self.refuse = False
        self.silent = False
        self.echo = True
        self.connections: list[FakeTransport] = []
        self.received: list[dict[str, Any]] = []
        # log widget id -> lines kept for replay to a client that connects (firmware ESPFACE_LOG_HISTORY)
        self.log_history: dict[str, list[dict[str, Any]]] = {}
        self.dialogs: dict[str, dict[str, Any]] = {}
        self.answers: list[dict[str, Any]] = []

    # ---- client side ------------------------------------------------------

    def transport(self) -> FakeTransport:
        return FakeTransport(self)

    @property
    def authed(self) -> list[FakeTransport]:
        return [c for c in self.connections if c.authed and not c.closed]

    def sent_of(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.received if m.get("t") == kind]

    # ---- device side actions ----------------------------------------------

    def push(self, msg: dict[str, Any]) -> None:
        for c in self.authed:
            c.deliver(msg)

    def update(self, **values: Any) -> None:
        self.values.update(values)
        for c in self.authed:
            v = {k: x for k, x in values.items() if c.shows(k)}
            if v:
                c.deliver({"t": "upd", "v": v})

    def rebuild(self, widgets: list[dict[str, Any]], rev: int | None = None) -> None:
        self.widgets = [dict(w) for w in widgets]
        self.rev = rev if rev is not None else self.rev + 1
        for c in self.authed:
            self._send_ui(c)

    def drop_all(self) -> None:
        for c in list(self.connections):
            c.drop()

    def log(self, msg: str, log_id: str | None = None, color: str | None = None, ts: int | None = None) -> None:
        """Like face.log(): stamped with the current uptime, kept for replay when it targets a log widget."""
        line: dict[str, Any] = {"t": "log", "msg": msg, "ts": self.up_ms if ts is None else ts}
        if log_id is not None:
            line["id"] = log_id
            self.log_history.setdefault(log_id, []).append(line)
        if color is not None:
            line["c"] = color
        self.push(line)

    def open_dialog(
        self, did: str, kind: str, msg: str, *, title: str | None = None, default: str | None = None, timeout: int = 60
    ) -> None:
        d: dict[str, Any] = {"t": "dlg", "id": did, "kind": kind, "msg": msg, "timeout": timeout}
        if title is not None:
            d["title"] = title
        if default is not None:
            d["def"] = default
        self.dialogs[did] = d
        self.push(d)

    def close_dialog(self, did: str, notify: bool = True) -> None:
        self.dialogs.pop(did, None)
        if notify:
            self.push({"t": "dlg", "id": did, "close": True})

    # ---- protocol ---------------------------------------------------------

    def first_page(self) -> str | None:
        return next((w["id"] for w in self.widgets if w["ty"] == "page"), None)

    def page_of(self, wid: str) -> str | None:
        w = next((x for x in self.widgets if x["id"] == wid), None)
        return (w or {}).get("page") or self.first_page()

    def handle(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        self.received.append(msg)
        if self.silent:
            return
        kind = msg.get("t")
        if kind == "hello":
            if c.chan is None and self.enc and isinstance(msg.get("kx"), dict):
                return self._kx(c, msg)
            if c.chan is None and self.require_enc:
                return c.deliver({"t": "err", "code": 11, "msg": "encryption required", "ref": "hello"})
            return self._hello(c, msg)
        if kind == "auth":
            return self._auth(c, msg)
        if not c.authed:
            return c.deliver({"t": "err", "code": 3, "msg": "unauthorized", "ref": kind})
        if kind == "page":
            return self._page(c, msg)
        if kind == "set":
            return self._set(c, msg)
        if kind == "sys" and msg.get("cmd") == "info":
            return c.deliver({"t": "sys", "cmd": "info", **self.info, "up": self.up_ms})
        if kind == "sys" and msg.get("cmd") == "reboot":
            return c.deliver({"t": "sys", "cmd": "reboot", "ok": True})
        if kind == "sys" and msg.get("cmd") == "ota.url":
            if "otaurl" not in self.caps:
                return c.deliver({"t": "err", "code": 8, "msg": "capability not available", "ref": "ota.url"})
            return c.deliver({"t": "sys", "cmd": "ota.url", "ok": True})
        if kind == "dlg":
            return self._dlg(c, msg)
        return None

    def _dlg(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        if msg.get("id") not in self.dialogs:
            return c.deliver({"t": "err", "code": 6, "msg": "unknown dialog", "ref": "dlg"})
        self.answers.append(msg)
        self.close_dialog(msg["id"])
        return None

    def _base_hello(self) -> dict[str, Any]:
        return {
            "t": "hello",
            "v": self.version,
            "name": self.name,
            "id": self.id,
            "fw": self.fw,
            "auth": "pin" if self.pin else "none",
            "up": self.up_ms,
            "caps": self.caps,
        }

    def _kx(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        kx = msg["kx"]
        method = kx.get("m")
        try:
            msg1 = bytes.fromhex(kx.get("d", ""))
        except ValueError:
            msg1 = b""
        if method == "nn":
            out = respond("nn", msg1)
        elif method == "psk":
            out = next((o for t in self.tokens if (o := respond("psk", msg1, psk_of(t)))), None)
        else:
            out = None
        if out is None:
            return c.deliver({"t": "kx", "m": method, "ms": ["nn", "psk"]})
        msg2, c.chan, c.h = out
        c.deliver({"t": "kx", "m": method, "d": msg2.hex()})
        return self._hello(c, {k: v for k, v in msg.items() if k != "kx"}, psk_ok=method == "psk")

    def _hello(self, c: FakeTransport, msg: dict[str, Any], psk_ok: bool = False) -> None:
        if len([x for x in self.authed if x is not c]) >= self.max_clients:
            c.deliver({"t": "err", "code": 9, "msg": "too many clients", "ref": "hello"})
            return c.drop()
        tok = msg.get("tok")
        if not self.pin or psk_ok or (tok and tok in self.tokens):
            c.deliver({**self._base_hello(), "ok": True})
            return self._authenticated(c)
        if self.locked_for:
            return c.deliver({**self._base_hello(), "ok": False, "lock": self.locked_for})
        c.nonce = secrets.token_hex(16)
        c.deliver({**self._base_hello(), "ok": False, "nonce": c.nonce})

    def _auth(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        if self.locked_for:
            return c.deliver({"t": "auth", "ok": False, "lock": self.locked_for})
        if not c.nonce or not isinstance(msg.get("mac"), str):
            return c.deliver({"t": "err", "code": 5, "msg": "bad auth", "ref": "auth"})
        ok = msg["mac"] == hmac_pin(self.pin or "", c.nonce, self.id, c.h)
        c.nonce = None
        if not ok:
            self.failed += 1
            if self.failed >= 5:
                self.failed = 0
                self.locked_for = 60
                return c.deliver({"t": "auth", "ok": False, "lock": 60})
            c.nonce = secrets.token_hex(16)
            return c.deliver({"t": "auth", "ok": False, "left": 5 - self.failed})
        self.failed = 0
        if self.flaky_auth and not self.flaked:
            self.flaked = True
            return c.deliver({"t": "err", "code": 5, "msg": "flaky auth", "ref": "auth"})
        tok = secrets.token_hex(16)
        self.tokens.add(tok)
        c.deliver({"t": "auth", "ok": True, "tok": tok})
        self._authenticated(c)

    def _authenticated(self, c: FakeTransport) -> None:
        """ui, upd, log history, open dialogs: the order of firmware Core::afterAuth."""
        c.authed = True
        c.page = self.first_page()
        self._send_ui(c)
        for lines in self.log_history.values():
            for line in lines:
                c.deliver(line)
        for d in self.dialogs.values():
            c.deliver(d)

    def _send_ui(self, c: FakeTransport) -> None:
        c.deliver({"t": "ui", "rev": self.rev, "w": self.widgets})
        c.deliver({"t": "upd", "v": {k: v for k, v in self.values.items() if c.shows(k)}})

    def _page(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        if msg.get("all") is True and "id" not in msg:
            if not self.page_all:
                return c.deliver({"t": "err", "code": 6, "msg": "unknown page", "ref": "page"})
            c.page = "*"
        elif any(w["id"] == msg.get("id") and w["ty"] == "page" for w in self.widgets):
            c.page = msg["id"]
        else:
            return c.deliver({"t": "err", "code": 6, "msg": "unknown page", "ref": "page"})
        c.deliver({"t": "upd", "v": {k: v for k, v in self.values.items() if c.shows(k)}})

    def _set(self, c: FakeTransport, msg: dict[str, Any]) -> None:
        w = next((x for x in self.widgets if x["id"] == msg.get("id")), None)
        if w is None:
            return c.deliver({"t": "err", "code": 6, "msg": "unknown widget", "ref": "set"})
        if w.get("ro") or w.get("dis"):
            c.deliver({"t": "err", "code": 7, "msg": "bad value", "ref": "set"})
            return c.deliver({"t": "upd", "v": {w["id"]: self.values.get(w["id"])}})
        if self.echo:
            self.update(**{w["id"]: msg.get("v")})


class FakeTransport(Transport):
    def __init__(self, device: FakeDevice) -> None:
        self.dev = device
        self.inbox: asyncio.Queue[Any] = asyncio.Queue()
        self.closed = False
        self.authed = False
        self.nonce: str | None = None
        self.page: str | None = None
        self.chan: Channel | None = None
        self.h = ""

    def shows(self, wid: str) -> bool:
        return self.page == "*" or self.dev.page_of(wid) == self.page

    def deliver(self, msg: dict[str, Any]) -> None:
        if self.closed:
            return
        text = json.dumps(msg)
        if self.chan is None or msg.get("t") == "kx":
            self.inbox.put_nowait(text)
            return
        for rec in self.chan.seal_message(text.encode()):
            self.inbox.put_nowait(rec)

    def drop(self) -> None:
        if not self.closed:
            self.closed = True
            self.authed = False
            self.inbox.put_nowait(_CLOSE)

    async def connect(self) -> None:
        if self.dev.refuse:
            raise TransportClosed("connection refused")
        self.dev.connections.append(self)

    async def send(self, text: str) -> None:
        if self.closed:
            raise TransportClosed("closed")
        assert len(text.encode()) <= 2048
        if self.chan is None:
            self.dev.handle(self, json.loads(text))

    async def send_bytes(self, data: bytes) -> None:
        if self.closed:
            raise TransportClosed("closed")
        opened = self.chan.open(data) if self.chan else None
        if opened is not None and not opened.binary:
            assert len(opened.data) <= 2048
            self.dev.handle(self, json.loads(opened.data))

    async def recv(self, timeout: float | None) -> str | bytes:
        item = await asyncio.wait_for(self.inbox.get(), timeout)
        if item is _CLOSE:
            self.inbox.put_nowait(_CLOSE)
            raise TransportClosed("closed")
        return item

    async def close(self) -> None:
        self.drop()
