"""pts, toast, log, dlg and ota.* through the session: replay on connect, dialogs, firmware update."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from custom_components.espface.client import ClientListener, Dialog, EspFaceClient, NoDialog, NotConnected, OtaState, codec
from tests.fakes import FakeDevice

LOG_WIDGETS: list[dict[str, Any]] = [
    {"id": "main", "ty": "page"},
    {"id": "term", "ty": "log", "lbl": "Log"},
    {"id": "ch", "ty": "chart", "series": [{"id": "a"}, {"id": "b"}]},
]


async def until(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.005)


class Events(ClientListener):
    def __init__(self) -> None:
        self.logs: list[tuple[str | None, str, str | None]] = []
        self.toasts: list[tuple[str, str]] = []
        self.points: list[tuple[str, str]] = []
        self.opened: list[Dialog] = []
        self.closed: list[Dialog] = []
        self.ota: list[OtaState | None] = []
        self.page_all: list[bool] = []

    def on_log(self, log_id: str | None, message: str, color: str | None) -> None:
        self.logs.append((log_id, message, color))

    def on_toast(self, level: str, message: str) -> None:
        self.toasts.append((level, message))

    def on_points(self, chart_id: str, series_id: str) -> None:
        self.points.append((chart_id, series_id))

    def on_dialog(self, dialog: Dialog) -> None:
        self.opened.append(dialog)

    def on_dialog_closed(self, dialog: Dialog) -> None:
        self.closed.append(dialog)

    def on_ota(self, ota: OtaState | None) -> None:
        self.ota.append(ota)

    def on_page_all(self, supported: bool) -> None:
        self.page_all.append(supported)


@pytest.fixture
async def clients() -> AsyncIterator[list[EspFaceClient]]:
    made: list[EspFaceClient] = []
    yield made
    for c in made:
        await c.stop()


@pytest.fixture
def start(clients: list[EspFaceClient]) -> Callable[..., tuple[EspFaceClient, Events]]:
    def _start(dev: FakeDevice, **kw: Any) -> tuple[EspFaceClient, Events]:
        ev = Events()
        kw.setdefault("page_all_settle", 0.05)
        client = EspFaceClient(dev.transport, listener=ev, clock=lambda: (1728700000, 0), backoff=lambda _: 0.01, **kw)
        clients.append(client)
        asyncio.get_running_loop().create_task(client.run())
        return client, ev

    return _start


async def replay_done(client: EspFaceClient) -> None:
    await until(lambda: client.connected and not client._replaying)


def device(**kw: Any) -> FakeDevice:
    return FakeDevice(widgets=LOG_WIDGETS, values={}, **kw)


async def test_replayed_log_history_never_fires(start: Callable[..., Any]) -> None:
    dev = device()
    dev.up_ms = 1000
    dev.log("boot", "term")
    dev.log("ready", "term", "#00ff00")
    dev.up_ms = 9000
    client, ev = start(dev)
    await replay_done(client)
    assert ev.logs == []
    dev.up_ms = 9500
    dev.log("pump on", "term", "#00aa00")
    dev.log("console line")
    await until(lambda: len(ev.logs) == 2)
    assert ev.logs == [("term", "pump on", "#00aa00"), (None, "console line", None)]

    dev.up_ms = 20000
    dev.drop_all()
    await until(lambda: client.sessions == 2)
    await replay_done(client)
    dev.log("after reconnect", "term")
    await until(lambda: len(ev.logs) == 3)
    assert ev.logs[-1] == ("term", "after reconnect", None)


async def test_live_line_inside_the_replay_window_fires(start: Callable[..., Any]) -> None:
    dev = device()
    dev.up_ms = 5000
    dev._page = lambda c, msg: None  # type: ignore[method-assign]
    client, ev = start(dev, page_all_settle=5.0)
    await until(lambda: client.connected and client.model.received_ui)
    assert client._replaying
    dev.push({"t": "log", "id": "term", "msg": "old", "ts": 4000})
    dev.push({"t": "log", "id": "term", "msg": "new", "ts": 5001})
    dev.push({"t": "log", "msg": "no stamp"})
    await until(lambda: len(ev.logs) == 2)
    assert [m for _, m, _ in ev.logs] == ["new", "no stamp"]


async def test_replay_window_closes_on_page_all_answer(start: Callable[..., Any]) -> None:
    dev = device()
    dev.up_ms = 5000
    client, ev = start(dev, page_all_settle=30.0)
    await until(lambda: client.connected and client._upds >= 2)
    assert not client._replaying
    # After the window an old stamp is a live line again (a device that sends stamps from its own clock).
    dev.push({"t": "log", "id": "term", "msg": "late", "ts": 10})
    await until(lambda: len(ev.logs) == 1)


async def test_duplicate_lines_in_one_session_fire_once(start: Callable[..., Any]) -> None:
    dev = device()
    client, ev = start(dev)
    await replay_done(client)
    for _ in range(3):
        dev.push({"t": "log", "id": "term", "msg": "same", "ts": 7000})
    dev.push({"t": "log", "id": "term", "msg": "other", "ts": 7000})
    await until(lambda: len(ev.logs) == 2)
    await asyncio.sleep(0.02)
    assert [m for _, m, _ in ev.logs] == ["same", "other"]


async def test_bad_log_and_toast_messages_are_ignored(start: Callable[..., Any]) -> None:
    dev = device()
    client, ev = start(dev)
    await replay_done(client)
    dev.push({"t": "log", "id": "term"})
    dev.push({"t": "log", "msg": 5})
    dev.push({"t": "toast", "lvl": "warn"})
    dev.push({"t": "toast", "lvl": "warn", "msg": "Overheating"})
    dev.push({"t": "toast", "lvl": "loud", "msg": "x"})
    dev.push({"t": "toast", "msg": 42})
    await until(lambda: len(ev.toasts) == 3)
    assert ev.toasts == [("warn", "Overheating"), ("info", "x"), ("info", "42")]
    assert ev.logs == []


async def test_points_keep_the_newest_per_series(start: Callable[..., Any]) -> None:
    dev = device()
    dev.up_ms = 10_000
    client, ev = start(dev)
    await replay_done(client)
    dev.push({"t": "pts", "id": "ch", "s": "a", "p": [[10_100, 1.5], [10_200, 2.5]]})
    dev.push({"t": "pts", "id": "ch", "s": "a", "p": [[10_150, 9.0]]})
    dev.push({"t": "pts", "id": "ch", "s": "b", "p": [[1_800_000_000_000, 7], ["x", 1], [1], [10_300, None]]})
    dev.push({"t": "pts", "id": "ch", "s": "a", "p": "nope"})
    await until(lambda: len(ev.points) == 2)
    await asyncio.sleep(0.02)
    assert ev.points == [("ch", "a"), ("ch", "b")]
    charts = client.model.charts["ch"]
    assert charts["a"][1] == 2.5
    assert charts["a"][0] == pytest.approx(client.device.hello_at + 200)
    assert charts["b"] == (1_800_000_000_000.0, 7)
    dev.rebuild([{"id": "main", "ty": "page"}])
    await until(lambda: "ch" not in client.model.charts)


async def test_dialogs_open_close_and_reconnect(start: Callable[..., Any]) -> None:
    dev = device()
    client, ev = start(dev)
    await replay_done(client)
    dev.open_dialog("d1", "confirm", "Erase all?", title="Erase")
    dev.open_dialog("d2", "prompt", "Name", default="Boiler", timeout=30)
    await until(lambda: len(ev.opened) == 2)
    assert ev.opened[0] == Dialog(id="d1", kind="confirm", message="Erase all?", title="Erase", default=None, timeout=60)
    assert ev.opened[1].default == "Boiler"
    assert ev.opened[1].timeout == 30
    assert client.open_dialog() == ev.opened[1]
    dev.push({"t": "dlg", "id": "d1", "kind": "confirm", "msg": "dup"})
    dev.push({"t": "dlg", "id": "dx", "kind": "alert", "msg": "unknown kind"})
    dev.push({"t": "dlg", "id": "ghost", "close": True})

    # d1 stays open across the reconnect (no second event), d2 closes while the client is away.
    dev.drop_all()
    dev.close_dialog("d2", notify=False)
    await until(lambda: client.sessions == 2)
    await replay_done(client)
    assert [d.id for d in ev.opened] == ["d1", "d2"]
    assert [d.id for d in ev.closed] == ["d2"]
    assert list(client.dialogs) == ["d1"]

    dev.close_dialog("d1")
    await until(lambda: len(ev.closed) == 2)
    assert client.dialogs == {}
    assert not dev.answers


async def test_dialog_replaced_while_away_fires_closed_then_new(start: Callable[..., Any]) -> None:
    dev = device()
    client, ev = start(dev)
    await replay_done(client)
    dev.open_dialog("d1", "confirm", "First?")
    await until(lambda: len(ev.opened) == 1)
    dev.drop_all()
    dev.dialogs["d1"] = {"t": "dlg", "id": "d1", "kind": "confirm", "msg": "Second?", "timeout": 60}
    await until(lambda: client.sessions == 2 and len(ev.opened) == 2)
    assert [d.message for d in ev.closed] == ["First?"]
    assert ev.opened[1].message == "Second?"


async def test_answer_dialog(start: Callable[..., Any]) -> None:
    dev = device()
    client, ev = start(dev)
    await replay_done(client)
    with pytest.raises(NoDialog):
        await client.answer_dialog(True)
    dev.open_dialog("c1", "confirm", "Sure?")
    dev.open_dialog("p1", "prompt", "Name", default="Boiler")
    await until(lambda: len(ev.opened) == 2)
    with pytest.raises(NoDialog):
        await client.answer_dialog(True, dialog_id="nope")
    await client.answer_dialog(True)
    await client.answer_dialog(True, "ignored", dialog_id="c1")
    await until(lambda: len(ev.closed) == 2)
    assert dev.answers == [{"t": "dlg", "id": "p1", "ok": True, "v": "Boiler"}, {"t": "dlg", "id": "c1", "ok": True}]
    dev.open_dialog("p2", "prompt", "Name")
    await until(lambda: len(ev.opened) == 3)
    await client.answer_dialog(False, "typed")
    await until(lambda: len(dev.answers) == 3)
    assert dev.answers[-1] == {"t": "dlg", "id": "p2", "ok": False}
    dev.open_dialog("p3", "prompt", "Name")
    await until(lambda: len(ev.opened) == 4)
    await client.answer_dialog(True, "Kitchen")
    await until(lambda: len(dev.answers) == 4)
    assert dev.answers[-1] == {"t": "dlg", "id": "p3", "ok": True, "v": "Kitchen"}
    await client.stop()
    with pytest.raises(NotConnected):
        await client.answer_dialog(True)


async def test_ota_url_success(start: Callable[..., Any]) -> None:
    dev = device(caps=["otaurl"])
    client, ev = start(dev)
    await replay_done(client)
    task = asyncio.ensure_future(client.ota_url("https://example.com/fw.bin"))
    await until(lambda: dev.sent_of("sys"))
    assert dev.sent_of("sys")[-1] == {"t": "sys", "cmd": "ota.url", "url": "https://example.com/fw.bin"}
    dev.push({"t": "sys", "cmd": "ota.progress", "pct": 40})
    await until(lambda: client.ota is not None and client.ota.pct == 40)
    dev.push({"t": "sys", "cmd": "ota.progress", "pct": 140})
    dev.push({"t": "sys", "cmd": "ota.done", "ok": True})
    result = await asyncio.wait_for(task, 2)
    assert result == OtaState(pct=100, done=True, ok=True, msg=None)
    assert any(o is not None and o.pct == 100 and not o.done for o in ev.ota)


@pytest.mark.parametrize(
    ("reply", "msg"),
    [
        ({"t": "sys", "cmd": "ota.done", "ok": False, "msg": "md5 mismatch"}, "md5 mismatch"),
        ({"t": "err", "code": 10, "msg": "url download not supported", "ref": "ota.url"}, "url download not supported"),
        ({"t": "err", "code": 9, "msg": "ota in progress", "ref": "ota.url"}, "ota in progress"),
        ({"t": "sys", "cmd": "ota.url", "ok": False, "msg": "bad url"}, "bad url"),
    ],
)
async def test_ota_url_failures(start: Callable[..., Any], reply: dict[str, Any], msg: str) -> None:
    dev = device(caps=["otaurl"])
    client, _ = start(dev)
    await replay_done(client)
    task = asyncio.ensure_future(client.ota_url("https://example.com/fw.bin"))
    await until(lambda: dev.sent_of("sys"))
    await asyncio.sleep(0.01)
    dev.push(reply)
    result = await asyncio.wait_for(task, 2)
    assert (result.done, result.ok, result.msg) == (True, False, msg)


async def test_ota_url_connection_lost_and_silence(start: Callable[..., Any]) -> None:
    dev = device(caps=["otaurl"])
    client, _ = start(dev)
    await replay_done(client)
    task = asyncio.ensure_future(client.ota_url("https://example.com/fw.bin"))
    await until(lambda: dev.sent_of("sys"))
    dev.push({"t": "sys", "cmd": "ota.progress", "pct": 10})
    await until(lambda: client.ota is not None and client.ota.pct == 10)
    dev.drop_all()
    result = await asyncio.wait_for(task, 2)
    assert (result.ok, result.msg, result.pct) == (False, "connection lost", 10)

    await until(lambda: client.connected)
    silent = await client.ota_url("https://example.com/fw.bin", idle_timeout=0.05)
    assert (silent.ok, silent.msg) == (False, "timeout")
    client.ota = None
    await client.stop()
    with pytest.raises(NotConnected):
        await client.ota_url("https://example.com/fw.bin")
    assert client.ota is None


def test_dlg_answer_codec() -> None:
    assert codec.dlg_answer("d1", True, "x") == {"t": "dlg", "id": "d1", "ok": True, "v": "x"}
    assert codec.dlg_answer("d1", False, "x") == {"t": "dlg", "id": "d1", "ok": False}
    assert codec.dlg_answer("d1", True) == {"t": "dlg", "id": "d1", "ok": True}
