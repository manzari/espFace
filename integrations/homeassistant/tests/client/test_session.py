"""Session state machine and reconnect loop against the in-memory device."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from custom_components.espface.client import (
    AuthStatus,
    ClientListener,
    ClientState,
    EspFaceClient,
    NotConnected,
    TransportClosed,
    probe,
)
from tests.client.test_enc import HS, B
from tests.fakes import FakeDevice


async def until(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.005)


class Recorder(ClientListener):
    def __init__(self) -> None:
        self.states: list[ClientState] = []
        self.page_all: list[bool] = []
        self.auth_failed: list[Any] = []
        self.encrypted: list[bool] = []
        self.values: list[str] = []
        self.props: list[str] = []
        self.uis = 0
        self.infos = 0

    def on_state(self, state: ClientState) -> None:
        self.states.append(state)

    def on_ui(self) -> None:
        self.uis += 1

    def on_values(self, ids: list[str]) -> None:
        self.values.extend(ids)

    def on_prop(self, widget_id: str) -> None:
        self.props.append(widget_id)

    def on_info(self) -> None:
        self.infos += 1

    def on_page_all(self, supported: bool) -> None:
        self.page_all.append(supported)

    def on_auth_failed(self, result: Any) -> None:
        self.auth_failed.append(result)

    def on_encrypted(self, encrypted: bool) -> None:
        self.encrypted.append(encrypted)


class Harness:
    def __init__(self, dev: FakeDevice, **kw: Any) -> None:
        self.dev = dev
        self.rec = Recorder()
        self.backoffs: list[int] = []
        kw.setdefault("page_all_settle", 0.05)
        self.client = EspFaceClient(dev.transport, listener=self.rec, clock=lambda: (1728700000, 120), backoff=self._backoff, **kw)
        self.task: asyncio.Task[None] | None = None

    def _backoff(self, attempt: int) -> float:
        self.backoffs.append(attempt)
        return 0.02

    def start(self) -> Harness:
        self.task = asyncio.create_task(self.client.run())
        return self

    async def ready(self) -> None:
        await until(lambda: self.client.connected and self.client.model.received_ui)


@pytest.fixture
async def harnesses() -> AsyncIterator[list[Harness]]:
    made: list[Harness] = []
    yield made
    for h in made:
        await h.client.stop()


@pytest.fixture
def make(harnesses: list[Harness]) -> Callable[..., Harness]:
    def _make(dev: FakeDevice, **kw: Any) -> Harness:
        h = Harness(dev, **kw).start()
        harnesses.append(h)
        return h

    return _make


async def test_no_pin_session_sends_hello_time_and_page_all(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    assert dev.received[:3] == [
        {"t": "hello", "v": 1, "client": "hub", "kx": {"m": "nn", "d": dev.received[0]["kx"]["d"]}},
        {"t": "time", "unix": 1728700000, "tz": 120},
        {"t": "page", "all": True},
    ]
    await until(lambda: h.client.page_all is True)
    assert h.rec.page_all == [True]
    assert h.client.model.values["name"] == "Boiler"
    assert h.client.device.device_id == "a1b2c3"
    assert ClientState.READY in h.rec.states


async def test_pin_probe_then_token_resume(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(pin="1234")
    first = await probe(dev.transport())
    assert first.status is AuthStatus.PIN_REQUIRED
    assert first.hello is not None
    assert first.hello["id"] == "a1b2c3"
    r = await probe(dev.transport(), pin="1234")
    assert r.status is AuthStatus.OK
    assert r.token in dev.tokens
    assert all(c.closed for c in dev.connections)
    again = await probe(dev.transport(), token=r.token)
    assert again.status is AuthStatus.OK
    assert again.token == r.token
    assert len(dev.sent_of("auth")) == 1
    h = make(dev, token=r.token)
    await h.ready()
    assert dev.received[-3]["tok"] == r.token
    assert dev.received[-3]["kx"]["m"] == "nn"


async def test_wrong_pin_reports_attempts_left() -> None:
    dev = FakeDevice(pin="1234")
    r = await probe(dev.transport(), pin="0000")
    assert r.status is AuthStatus.BAD_PIN
    assert r.left == 4


async def test_lockout_after_five_wrong_pins() -> None:
    dev = FakeDevice(pin="1234")
    results = [await probe(dev.transport(), pin="9999") for _ in range(5)]
    assert [r.left for r in results[:4]] == [4, 3, 2, 1]
    assert results[4].status is AuthStatus.LOCKED
    assert results[4].lock == 60
    hello_locked = await probe(dev.transport())
    assert hello_locked.status is AuthStatus.LOCKED
    assert hello_locked.lock == 60
    right_pin = await probe(dev.transport(), pin="1234")
    assert right_pin.status is AuthStatus.LOCKED


async def test_rejected_token_stops_the_loop(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(pin="1234")
    h = make(dev, token="dead" * 8)
    assert h.task is not None
    await asyncio.wait_for(h.task, 2)
    assert h.client.state is ClientState.AUTH_FAILED
    assert len(h.rec.auth_failed) == 1
    assert h.rec.auth_failed[0].token_rejected
    assert len(dev.connections) == 1
    assert h.backoffs == []


async def test_rejected_token_during_lockout_is_auth_failure(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(pin="1234")
    dev.locked_for = 30
    h = make(dev, token="dead" * 8)
    assert h.task is not None
    await asyncio.wait_for(h.task, 2)
    assert h.rec.auth_failed[0].status is AuthStatus.LOCKED


async def test_busy_device_is_retried_with_backoff(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(max_clients=1)
    occupant = make(dev)
    await occupant.ready()
    h = make(dev)
    await until(lambda: len(h.backoffs) >= 3)
    assert h.backoffs[:3] == [0, 1, 2]
    assert h.client.last_auth is not None
    assert h.client.last_auth.status is AuthStatus.BUSY
    assert not h.client.connected
    await occupant.client.stop()
    await h.ready()


async def test_legacy_page_answer(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(page_all=False)
    h = make(dev, page_all_settle=5)
    await h.ready()
    await until(lambda: h.client.page_all is False)
    assert h.rec.page_all == [False]
    assert "temp" in h.client.model.values
    assert "name" not in h.client.model.values
    assert h.client.connected


async def test_flaky_auth_retries_once_with_fresh_nonce() -> None:
    dev = FakeDevice(pin="1234", flaky_auth=True)
    r = await probe(dev.transport(), pin="1234")
    assert r.status is AuthStatus.OK
    assert len(dev.sent_of("auth")) == 2
    assert len(dev.sent_of("hello")) == 2


async def test_reconnect_resets_backoff_after_authentication(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    dev.drop_all()
    await until(lambda: h.client.sessions == 2 and h.client.connected)
    dev.drop_all()
    await until(lambda: h.client.sessions == 3 and h.client.connected)
    assert h.backoffs == [0, 0]
    assert ClientState.OFFLINE in h.rec.states


async def test_refused_connections_grow_the_backoff(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    dev.refuse = True
    h = make(dev)
    await until(lambda: len(h.backoffs) >= 3)
    dev.refuse = False
    await h.ready()
    assert h.backoffs[:3] == [0, 1, 2]
    n = len(h.backoffs)
    dev.drop_all()
    await until(lambda: len(h.backoffs) > n)
    assert h.backoffs[n] == 0


async def test_silent_device_times_out(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev, idle_timeout=0.2)
    await h.ready()
    await until(lambda: h.client.sessions >= 2)


async def test_handshake_timeout_is_retried(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    dev.silent = True
    h = make(dev, handshake_timeout=0.05)
    await until(lambda: len(h.backoffs) >= 2)
    dev.silent = False
    await h.ready()


async def test_unsupported_protocol_major(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(version=2)
    h = make(dev)
    await until(lambda: len(h.backoffs) >= 2)
    assert h.client.last_auth is not None
    assert h.client.last_auth.status is AuthStatus.UNSUPPORTED
    assert not h.client.connected


async def test_set_ev_and_sys(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    await h.client.set("pump", True)
    await until(lambda: h.client.model.values.get("pump") is True)
    await h.client.set("target", 65.0)
    await h.client.ev("reset")
    await h.client.ev("horn", 1)
    await h.client.sys("reboot")
    assert {"t": "set", "id": "target", "v": 65} in dev.received
    assert {"t": "ev", "id": "reset"} in dev.received
    assert {"t": "ev", "id": "horn", "v": 1} in dev.received
    assert {"t": "sys", "cmd": "reboot"} in dev.received
    await h.client.stop()
    with pytest.raises(NotConnected):
        await h.client.set("pump", False)


async def test_rejected_set_is_logged(make: Callable[..., Harness], caplog: pytest.LogCaptureFixture) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    with caplog.at_level(logging.WARNING):
        await h.client.set("temp", 5)
        await until(lambda: "rejected a value" in caplog.text)


async def test_dialogs_are_never_answered_and_unknown_messages_ignored(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    dev.push({"t": "dlg", "id": "d1", "kind": "confirm", "msg": "Erase?"})
    dev.push({"t": "toast", "lvl": "info", "msg": "hi"})
    dev.push({"t": "log", "msg": "boot"})
    dev.push({"t": "pts", "id": "c", "s": "a", "p": [[1, 2]]})
    dev.push({"t": "hologram", "x": 1})
    dev.push({"t": "err", "code": 6, "ref": "dlg"})
    dev.update(temp=50)
    await until(lambda: h.client.model.values["temp"] == 50)
    assert not dev.sent_of("dlg")
    assert h.client.connected


async def test_prop_and_ui_rebuild(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    dev.push({"t": "prop", "id": "temp", "p": {"lbl": "Hot", "unit": "°F"}})
    await until(lambda: h.rec.props == ["temp"])
    assert h.client.model.widgets["temp"]["unit"] == "°F"
    uis = h.rec.uis
    dev.rebuild([{"id": "only", "ty": "label"}], rev=1)
    await until(lambda: h.rec.uis == uis + 1)
    assert list(h.client.model.widgets) == ["only"]
    assert h.client.model.rev == 1


async def test_info_poll_and_stable_boot_time(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(caps=["info", "reboot"])
    dev.up_ms = 3_600_000
    h = make(dev, info_interval=0.05)
    await h.ready()
    await until(lambda: h.rec.infos >= 1)
    assert h.client.device.info["rssi"] == -58
    boot = h.client.device.boot_time
    assert boot is not None
    dev.up_ms += 7000
    n = h.rec.infos
    await until(lambda: h.rec.infos >= n + 2)
    assert h.client.device.boot_time == boot
    dev.up_ms = 1000
    n = h.rec.infos
    await until(lambda: h.rec.infos >= n + 2)
    assert h.client.device.boot_time is not None
    assert h.client.device.boot_time > boot + 3000
    assert len(dev.sent_of("sys")) >= 4


async def test_no_info_poll_without_cap(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(caps=[])
    h = make(dev, info_interval=0.01)
    await h.ready()
    await asyncio.sleep(0.05)
    assert not dev.sent_of("sys")


# ---- encrypted channel ----------------------------------------------------------------------


def hellos(dev: FakeDevice) -> list[dict[str, Any]]:
    return dev.sent_of("hello")


async def test_nn_session_runs_inside_the_channel(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(enc=True)
    h = make(dev)
    await h.ready()
    kx = hellos(dev)[0]["kx"]
    assert kx["m"] == "nn"
    assert len(kx["d"]) == 64
    assert "tok" not in hellos(dev)[0]
    assert dev.connections[0].chan is not None
    assert h.client.encrypted
    assert h.rec.encrypted == [True]
    await h.client.set("target", 65)
    await until(lambda: h.client.model.values.get("target") == 65)
    assert {"t": "set", "id": "target", "v": 65} in dev.received


async def test_flag_is_reported_once_and_kept_across_reconnects(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(enc=True)
    h = make(dev)
    await h.ready()
    dev.drop_all()
    await until(lambda: h.client.sessions == 2 and h.client.connected)
    assert h.rec.encrypted == [True]
    assert hellos(dev)[1]["kx"]["m"] == "nn"


async def test_pin_proof_is_bound_and_token_resumes_with_psk() -> None:
    dev = FakeDevice(pin="1234", enc=True)
    first = await probe(dev.transport(), pin="1234")
    assert first.status is AuthStatus.OK
    assert first.encrypted
    assert first.token in dev.tokens
    again = await probe(dev.transport(), token=first.token, encrypted=True)
    assert again.status is AuthStatus.OK
    assert again.token == first.token
    assert len(dev.sent_of("auth")) == 1
    last = hellos(dev)[-1]
    assert last["kx"]["m"] == "psk"
    assert len(last["kx"]["d"]) == 96
    assert "tok" not in last
    assert not any(h.get("tok") for h in hellos(dev))


async def test_psk_refused_drops_the_token_and_goes_on_with_nn() -> None:
    dev = FakeDevice(pin="1234", enc=True)
    r = await probe(dev.transport(), token="dead" * 8, encrypted=True)
    assert r.status is AuthStatus.PIN_REQUIRED
    assert r.token_rejected
    assert r.encrypted
    assert [h["kx"]["m"] for h in hellos(dev)] == ["psk", "nn"]
    assert len(dev.connections) == 1
    assert not any(h.get("tok") for h in hellos(dev))


async def test_psk_refused_by_a_device_without_pin_continues(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(enc=True)
    h = make(dev, token="dead" * 8, encrypted=True)
    await h.ready()
    assert h.client.last_auth is not None
    assert h.client.last_auth.token_rejected


async def test_legacy_token_travels_with_nn_and_sets_the_flag() -> None:
    dev = FakeDevice(pin="1234", enc=True)
    dev.tokens.add("ab" * 16)
    r = await probe(dev.transport(), token="ab" * 16)
    assert r.status is AuthStatus.OK
    assert r.encrypted
    assert r.token == "ab" * 16
    assert hellos(dev)[0]["tok"] == "ab" * 16
    assert hellos(dev)[0]["kx"]["m"] == "nn"
    assert not dev.sent_of("auth")


async def test_device_without_encryption_continues_in_plaintext(make: Callable[..., Harness]) -> None:
    dev = FakeDevice()
    h = make(dev)
    await h.ready()
    assert "kx" in hellos(dev)[0]
    assert dev.connections[0].chan is None
    assert not h.client.encrypted
    assert h.rec.encrypted == []


async def test_downgrade_is_reported_and_nothing_secret_is_sent(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(pin="1234")
    h = make(dev, token="ab" * 16, encrypted=True)
    assert h.task is not None
    await asyncio.wait_for(h.task, 2)
    assert h.client.state is ClientState.AUTH_FAILED
    assert h.rec.auth_failed[0].status is AuthStatus.DOWNGRADE
    assert h.client.encrypted
    assert [m["t"] for m in dev.received] == ["hello"]
    assert "tok" not in dev.received[0]
    assert dev.received[0]["kx"]["m"] == "psk"
    assert h.rec.uis == 0


async def test_downgrade_without_token_uses_nn_and_stops() -> None:
    dev = FakeDevice()
    r = await probe(dev.transport(), encrypted=True)
    assert r.status is AuthStatus.DOWNGRADE
    assert r.hello is None
    assert hellos(dev)[0]["kx"]["m"] == "nn"


async def test_require_enc_device_accepts_the_channel() -> None:
    dev = FakeDevice(require_enc=True)
    r = await probe(dev.transport())
    assert r.status is AuthStatus.OK
    assert r.encrypted


async def test_require_enc_device_without_the_channel_closes_the_probe() -> None:
    dev = FakeDevice(require_enc=True)
    dev.enc = False
    with pytest.raises(TransportClosed):
        await probe(dev.transport(), timeout=0.5)


async def test_bad_key_exchange_closes_and_reconnects(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(enc=True)
    dev._kx = lambda c, m: c.deliver({"t": "kx", "m": "nn", "d": "00" * 48})  # type: ignore[method-assign]
    with pytest.raises(TransportClosed):
        await probe(dev.transport())
    h = make(dev)
    await until(lambda: len(h.backoffs) >= 2)
    assert not h.client.connected
    assert not h.client.encrypted


async def test_plaintext_frames_are_ignored_inside_the_channel(make: Callable[..., Harness]) -> None:
    dev = FakeDevice(enc=True)
    h = make(dev)
    await h.ready()
    conn = dev.connections[0]
    conn.inbox.put_nowait('{"t":"upd","v":{"target":99}}')
    dev.update(pump=True)
    await until(lambda: h.client.model.values.get("pump") is True)
    assert h.client.model.values["target"] == 60


async def test_big_messages_cross_the_channel_in_chunks(make: Callable[..., Harness]) -> None:
    widgets = [{"id": f"w{i}", "ty": "label", "lbl": "x" * 40} for i in range(60)]
    widgets.append({"id": "name", "ty": "text", "lbl": "Name", "maxlen": 1500})
    dev = FakeDevice(enc=True, widgets=widgets, values={})
    h = make(dev)
    await h.ready()
    assert len(h.client.model.widgets) == 61
    await h.client.set("name", "q" * 1500)
    await until(lambda: h.client.model.values.get("name") == "q" * 1500)


async def test_injected_ephemeral_key_gives_the_vector_message() -> None:
    dev = FakeDevice(enc=True)
    r = await probe(dev.transport(), new_key=lambda: B(HS["nn"]["e_c"]))
    assert r.status is AuthStatus.OK
    assert hellos(dev)[0]["kx"] == {"m": "nn", "d": HS["nn"]["msg1"]}
