"""The client against tools/fake-device over real WebSockets. Skipped unless the ESPFACE_FAKE_WS* variables are set."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp
import pytest

from custom_components.espface.client import AuthStatus, ClientListener, ClientState, Dialog, EspFaceClient, WsTransport, probe

FAKE = os.environ.get("ESPFACE_FAKE_WS")  # --pin=1234
DROP = os.environ.get("ESPFACE_FAKE_WS_DROP")  # --pin=1234 --drop-every 8
BUSY = os.environ.get("ESPFACE_FAKE_WS_BUSY")  # --max-clients 1
FLAKY = os.environ.get("ESPFACE_FAKE_WS_FLAKY")  # --pin=1234 --flaky-auth
LEGACY = os.environ.get("ESPFACE_FAKE_WS_LEGACY")  # --no-page-all
NOENC = os.environ.get("ESPFACE_FAKE_WS_NOENC")  # --pin=1234 --no-enc
REQENC = os.environ.get("ESPFACE_FAKE_WS_REQENC")  # --pin=1234 --require-enc


def needs(url: str | None, var: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(not url, reason=f"{var} not set")


async def until(cond: Callable[[], bool], timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.02)


class PageAll(ClientListener):
    def __init__(self) -> None:
        self.page_all: list[bool] = []

    def on_page_all(self, supported: bool) -> None:
        self.page_all.append(supported)


@pytest.fixture
async def http() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
async def clients() -> AsyncIterator[list[EspFaceClient]]:
    made: list[EspFaceClient] = []
    yield made
    for c in made:
        await c.stop()


def start(clients: list[EspFaceClient], http: aiohttp.ClientSession, url: str, **kw: Any) -> EspFaceClient:
    client = EspFaceClient(lambda: WsTransport(http, url), **kw)
    clients.append(client)
    asyncio.get_running_loop().create_task(client.run())
    return client


async def pin_token(http: aiohttp.ClientSession, url: str) -> str:
    r = await probe(WsTransport(http, url), pin="1234")
    assert r.status is AuthStatus.OK, r
    assert r.token
    return r.token


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_pin_auth_then_token_resume(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FAKE
    first = await probe(WsTransport(http, FAKE))
    assert first.status is AuthStatus.PIN_REQUIRED
    assert first.hello
    assert first.hello["auth"] == "pin"
    wrong = await probe(WsTransport(http, FAKE), pin="0000")
    assert wrong.status is AuthStatus.BAD_PIN
    assert wrong.left is not None
    assert wrong.left >= 1
    token = await pin_token(http, FAKE)
    again = await probe(WsTransport(http, FAKE), token=token)
    assert again.status is AuthStatus.OK
    assert again.token == token
    client = start(clients, http, FAKE, token=token)
    await until(lambda: client.connected and client.model.received_ui)
    assert client.model.widgets["temp"]["ty"] == "gauge"
    assert client.device.has_cap("info")


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_set_and_echo(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FAKE
    client = start(clients, http, FAKE, token=await pin_token(http, FAKE))
    await until(lambda: client.connected and "pump" in client.model.values)
    want = not client.model.values["pump"]
    await client.set("pump", want)
    await until(lambda: client.model.values["pump"] is want)
    await client.set("target", 61.0)
    await until(lambda: client.model.values.get("target") == 61)
    await client.set("pump", not want)
    await until(lambda: client.model.values["pump"] is (not want))


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_values_from_other_pages_after_page_all(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FAKE
    listener = PageAll()
    client = start(clients, http, FAKE, token=await pin_token(http, FAKE), listener=listener, page_all_settle=1.0)
    await until(lambda: client.connected and client.model.received_ui)
    first = next(w for w, x in client.model.widgets.items() if x["ty"] == "page")
    await until(lambda: any(client.model.page_of(w) != first for w in client.model.values if w in client.model.widgets))
    assert client.model.values.get("name") == "Boiler"
    assert "col" in client.model.values
    await until(lambda: client.page_all is True)
    assert listener.page_all == [True]


class Recorder(ClientListener):
    def __init__(self) -> None:
        self.logs: list[tuple[str | None, str, str | None]] = []
        self.toasts: list[tuple[str, str]] = []
        self.dialogs: list[Dialog] = []
        self.closed: list[Dialog] = []

    def on_log(self, log_id: str | None, message: str, color: str | None) -> None:
        self.logs.append((log_id, message, color))

    def on_toast(self, level: str, message: str) -> None:
        self.toasts.append((level, message))

    def on_dialog(self, dialog: Dialog) -> None:
        self.dialogs.append(dialog)

    def on_dialog_closed(self, dialog: Dialog) -> None:
        self.closed.append(dialog)


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_log_history_is_not_reported_and_dialogs_are_answered(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FAKE
    token = await pin_token(http, FAKE)
    first = Recorder()
    a = start(clients, http, FAKE, token=token, listener=first)
    await until(lambda: a.page_all is True)
    await a.ev("horn", 1)
    await until(lambda: ("term", "horn pressed", "#ff8800") in first.logs)

    second = Recorder()
    b = start(clients, http, FAKE, token=token, listener=second)
    await until(lambda: b.page_all is True)
    await asyncio.sleep(0.3)
    assert second.logs == []
    await a.ev("horn", 0)
    await until(lambda: bool(second.logs))
    await asyncio.sleep(0.2)
    assert second.logs == [("term", "horn released", "#ff8800")]

    await b.ev("erase")
    await until(lambda: bool(second.dialogs))
    dialog = second.dialogs[0]
    assert (dialog.kind, dialog.title, dialog.message) == ("confirm", "Erase", "Erase all stored data?")
    assert first.dialogs == [dialog]
    await b.answer_dialog(False)
    await until(lambda: ("info", "Erase cancelled") in second.toasts and bool(second.closed))
    assert second.closed[0].id == dialog.id
    await until(lambda: not a.dialogs)


@needs(DROP, "ESPFACE_FAKE_WS_DROP")
async def test_reconnect_with_drop_every(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert DROP
    states: list[ClientState] = []

    class Rec(ClientListener):
        def on_state(self, state: ClientState) -> None:
            states.append(state)

    client = start(clients, http, DROP, token=await pin_token(http, DROP), listener=Rec())
    await until(lambda: client.sessions >= 3, timeout=20)
    assert states.count(ClientState.READY) >= 3
    assert ClientState.OFFLINE in states
    assert ClientState.AUTH_FAILED not in states
    assert client.model.received_ui


@needs(BUSY, "ESPFACE_FAKE_WS_BUSY")
async def test_busy_device_is_retried(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert BUSY
    occupant = start(clients, http, BUSY)
    await until(lambda: occupant.connected)
    delays: list[int] = []

    def backoff(attempt: int) -> float:
        delays.append(attempt)
        return 0.2

    waiting = start(clients, http, BUSY, backoff=backoff)
    await until(lambda: len(delays) >= 2)
    assert waiting.last_auth is not None
    assert waiting.last_auth.status is AuthStatus.BUSY
    assert not waiting.connected
    assert delays[:2] == [0, 1]
    await occupant.stop()
    await until(lambda: waiting.connected and waiting.model.received_ui)


@needs(FLAKY, "ESPFACE_FAKE_WS_FLAKY")
async def test_flaky_auth(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FLAKY
    token = await pin_token(http, FLAKY)
    client = start(clients, http, FLAKY, token=token)
    await until(lambda: client.connected and client.model.received_ui)


@needs(LEGACY, "ESPFACE_FAKE_WS_LEGACY")
async def test_no_page_all_fallback(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert LEGACY
    listener = PageAll()
    client = start(clients, http, LEGACY, listener=listener)
    await until(lambda: client.page_all is False)
    assert listener.page_all == [False]
    assert client.connected
    assert client.model.page_count() > 1
    assert "temp" in client.model.values
    first = next(w for w, x in client.model.widgets.items() if x["ty"] == "page")
    await asyncio.sleep(0.5)
    assert all(client.model.page_of(w) == first for w in client.model.values if w in client.model.widgets)
    assert "name" not in client.model.values


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_default_fake_encrypts_and_resumes_with_psk(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert FAKE
    first = await probe(WsTransport(http, FAKE), pin="1234")
    assert first.status is AuthStatus.OK
    assert first.encrypted
    assert first.token
    resumed = await probe(WsTransport(http, FAKE), token=first.token, encrypted=True)
    assert resumed.status is AuthStatus.OK
    assert resumed.encrypted
    assert resumed.token == first.token
    client = start(clients, http, FAKE, token=first.token, encrypted=True)
    await until(lambda: client.connected and client.model.received_ui)
    await client.set("target", 62.0)
    await until(lambda: client.model.values.get("target") == 62)


@needs(FAKE, "ESPFACE_FAKE_WS")
async def test_unknown_token_with_psk_falls_back_to_pin(http: aiohttp.ClientSession) -> None:
    assert FAKE
    r = await probe(WsTransport(http, FAKE), token="f" * 32, encrypted=True)
    assert r.status is AuthStatus.PIN_REQUIRED
    assert r.token_rejected
    assert r.encrypted


@needs(NOENC, "ESPFACE_FAKE_WS_NOENC")
async def test_device_without_encryption_runs_in_plaintext(http: aiohttp.ClientSession, clients: list[EspFaceClient]) -> None:
    assert NOENC
    r = await probe(WsTransport(http, NOENC), pin="1234")
    assert r.status is AuthStatus.OK
    assert not r.encrypted
    client = start(clients, http, NOENC, token=r.token)
    await until(lambda: client.connected and client.model.received_ui)
    assert not client.encrypted


@needs(NOENC, "ESPFACE_FAKE_WS_NOENC")
async def test_known_encrypting_device_that_answers_in_plaintext_is_a_downgrade(
    http: aiohttp.ClientSession, clients: list[EspFaceClient]
) -> None:
    assert NOENC
    r = await probe(WsTransport(http, NOENC), token="a" * 32, encrypted=True)
    assert r.status is AuthStatus.DOWNGRADE
    failed: list[Any] = []

    class Failed(ClientListener):
        def on_auth_failed(self, result: Any) -> None:
            failed.append(result)

    client = start(clients, http, NOENC, token="a" * 32, encrypted=True, listener=Failed())
    await until(lambda: failed)
    assert failed[0].status is AuthStatus.DOWNGRADE
    assert client.state is ClientState.AUTH_FAILED


@needs(REQENC, "ESPFACE_FAKE_WS_REQENC")
async def test_require_enc_device_accepts_the_channel_and_refuses_plaintext(http: aiohttp.ClientSession) -> None:
    assert REQENC
    r = await probe(WsTransport(http, REQENC), pin="1234")
    assert r.status is AuthStatus.OK
    assert r.encrypted
    async with http.ws_connect(REQENC) as ws:
        await ws.send_str('{"t":"hello","v":1,"client":"hub"}')
        msg = await ws.receive_json(timeout=5)
    assert msg["t"] == "err"
    assert msg["code"] == 11
