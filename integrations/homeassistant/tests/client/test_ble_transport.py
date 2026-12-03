"""BleTransport against a fake GATT client: framing, reassembly, link loss, connect failures, waiting for advertisements."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest
from bleak.exc import BleakError

from custom_components.espface.client import BleTransport, ClientState, EspFaceClient, TransportClosed, parse_ble_info, read_ble_info
from tests.ble_fakes import FakeLink, FakePeripheral
from tests.fakes import FakeDevice
from tests.vectors import load_vectors

UI = next(v["msg"] for v in load_vectors() if v["name"] == "ui full showcase")


async def until(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.005)


def setup(mtu: int = 23, **kw: Any) -> tuple[FakeDevice, FakePeripheral, FakeLink]:
    dev = FakeDevice()
    per = FakePeripheral(dev, mtu=mtu, **kw)
    return dev, per, FakeLink(per)


async def connected(link: FakeLink, **kw: Any) -> BleTransport:
    t = BleTransport(link, **kw)
    await t.connect()
    return t


def test_parse_ble_info() -> None:
    assert parse_ble_info(b"Boiler\0a1b2c3") == ("Boiler", "a1b2c3")
    assert parse_ble_info(bytearray("Küche\0a1b2c3 ".encode())) == ("Küche", "a1b2c3")
    assert parse_ble_info(b"\0a1b2c3") == ("", "a1b2c3")
    assert parse_ble_info(b"noid") is None
    assert parse_ble_info(b"\0") is None
    assert parse_ble_info(b"") is None


async def test_read_info_reads_and_disconnects() -> None:
    _, per, link = setup()
    assert await read_ble_info(link) == ("Fake boiler", "a1b2c3")
    assert per.client.reads == 1
    assert not per.client.is_connected
    assert per.client.writes == []


async def test_read_info_without_service_or_connection() -> None:
    _, per, link = setup(info=False)
    assert await read_ble_info(link) is None
    assert not per.client.is_connected
    per.fail = BleakError("out of connection slots")
    with pytest.raises(TransportClosed, match="slots"):
        await read_ble_info(link)


async def test_chunked_send_with_response_within_the_att_limit() -> None:
    dev, per, link = setup(mtu=185)
    t = await connected(link)
    client = per.client
    assert client.subscribed is not None
    assert t.payload_max == 180
    assert t.describe() == {"open": True, "payload": 180, "write_response": True}
    big = json.dumps({"t": "set", "id": "x", "v": "y" * 400}, separators=(",", ":"))
    await t.send(big)
    assert len(client.writes) == 3
    assert all(len(p) <= 182 for p in client.writes)
    assert client.responses == [True] * 3
    assert dev.received == [json.loads(big)]
    # a renegotiated MTU changes the packet size of the next message
    per.mtu = 512
    await t.send(big)
    assert len(client.writes) == 4
    assert len(client.writes[-1]) == len(big) + 2
    assert dev.received[-1] == json.loads(big)
    await t.close()


async def test_write_without_response_when_rx_offers_only_that() -> None:
    _, per, link = setup(rx_properties=("write-without-response",))
    t = await connected(link)
    await t.send('{"t":"time","unix":1,"tz":0}')
    assert per.client.responses == [False, False]
    await t.close()


async def test_notifications_are_reassembled() -> None:
    _, per, link = setup(mtu=23)
    t = await connected(link)
    per.client.hold_notify = True
    per.client.conn.deliver(UI)
    pkts = len(per.client.held)
    assert pkts > 100
    per.client.release(pkts - 1)
    with pytest.raises(TimeoutError):
        await t.recv(0.02)
    per.client.release()
    assert json.loads(await t.recv(1)) == UI
    await t.close()


async def test_link_loss_mid_message_drops_the_partial_one() -> None:
    _, per, link = setup(mtu=23)
    t = await connected(link)
    per.client.conn.deliver({"t": "upd", "v": {"temp": 1}})
    per.client.hold_notify = True
    per.client.conn.deliver(UI)
    per.client.release(3)
    per.client.link_lost()
    assert json.loads(await t.recv(1)) == {"t": "upd", "v": {"temp": 1}}
    with pytest.raises(TransportClosed, match="disconnected"):
        await t.recv(1)
    with pytest.raises(TransportClosed):
        await t.recv(1)
    with pytest.raises(TransportClosed):
        await t.send("{}")
    assert not t.is_open
    await t.close()


async def test_connect_failures() -> None:
    _, per, link = setup()
    per.fail = BleakError("le-connection-abort-by-local")
    with pytest.raises(TransportClosed, match="abort"):
        await BleTransport(link).connect()
    per.fail = None
    _, per, link = setup(service=False)
    with pytest.raises(TransportClosed, match="no espFace GATT service"):
        await BleTransport(link).connect()
    assert not per.client.is_connected


async def test_connect_times_out() -> None:
    _, _, link = setup()

    async def slow(_on_disconnect: Callable[[], None]) -> Any:
        await asyncio.sleep(10)

    link.connect = slow  # type: ignore[method-assign]
    with pytest.raises(TransportClosed, match="timed out"):
        await BleTransport(link, connect_timeout=0.05).connect()


async def test_waits_for_an_advertisement_before_connecting() -> None:
    _, per, link = setup()
    link.is_present = False
    t = BleTransport(link)
    task = asyncio.create_task(t.connect())
    await until(lambda: t.waiting)
    await asyncio.sleep(0.05)
    assert not task.done()
    assert per.clients == []
    link.advertise()
    await asyncio.wait_for(task, 1)
    assert not t.waiting
    assert t.is_open
    assert link.waits == 1
    await t.close()


async def test_no_wait_fails_at_once_when_not_in_range() -> None:
    _, per, link = setup()
    link.is_present = False
    with pytest.raises(TransportClosed, match="no Bluetooth adapter or proxy"):
        await BleTransport(link, wait=False).connect()
    assert per.clients == []
    assert link.waits == 0


async def test_write_failure_closes_the_transport() -> None:
    _, per, link = setup()
    t = await connected(link)
    per.client.fail_writes = BleakError("Not connected")
    with pytest.raises(TransportClosed, match="write failed"):
        await t.send('{"t":"ev","id":"b"}')
    with pytest.raises(TransportClosed):
        await t.recv(1)
    await t.close()
    assert not per.client.is_connected


async def test_concurrent_sends_do_not_interleave() -> None:
    dev, per, link = setup(mtu=23)
    per.write_delay = 0.001
    t = await connected(link)
    a = json.dumps({"t": "set", "id": "a", "v": "a" * 200})
    b = json.dumps({"t": "set", "id": "b", "v": "b" * 200})
    await asyncio.gather(t.send(a), t.send(b))
    assert dev.received == [json.loads(a), json.loads(b)]
    await t.close()


async def test_oversize_device_message_is_dropped_and_the_next_arrives() -> None:
    _, per, link = setup(mtu=23)
    t = await connected(link, max_message=1000)
    per.client.conn.deliver(UI)
    per.client.conn.deliver({"t": "toast", "msg": "hi"})
    assert json.loads(await t.recv(1)) == {"t": "toast", "msg": "hi"}
    await t.close()


async def test_close_is_idempotent() -> None:
    _, per, link = setup()
    t = await connected(link)
    await t.close()
    await t.close()
    assert not per.client.is_connected
    with pytest.raises(TransportClosed):
        await t.recv(None)


# ---- the session over BLE --------------------------------------------------------


class Session:
    def __init__(self, link: FakeLink, **kw: Any) -> None:
        kw.setdefault("page_all_settle", 0.05)
        self.client = EspFaceClient(lambda: BleTransport(link), clock=lambda: (1728700000, 120), backoff=lambda _n: 0.02, **kw)
        self.task = asyncio.create_task(self.client.run())

    async def ready(self) -> None:
        await until(lambda: self.client.connected and self.client.model.received_ui)

    async def stop(self) -> None:
        await self.client.stop()


async def test_session_at_mtu_23_without_idle_timeout() -> None:
    dev, per, link = setup(mtu=23)
    s = Session(link, idle_timeout=0.05)
    try:
        await s.ready()
        assert per.client.unsubscribed_drops == 0
        assert dev.received[0] == {"t": "hello", "v": 1, "client": "hub"}
        assert dev.sent_of("time")
        assert s.client.model.values["temp"] == 42.5
        await s.client.set("pump", True)
        await until(lambda: s.client.model.values["pump"] is True)
        assert all(len(p) <= 20 for c in per.clients for p in c.writes)
        # nothing arrives for longer than the idle timeout: BLE relies on the link layer, so the session stays
        await asyncio.sleep(0.2)
        assert s.client.connected
        assert len(per.clients) == 1
    finally:
        await s.stop()
    assert not per.client.is_connected


async def test_session_reconnects_after_link_loss() -> None:
    dev, per, link = setup(mtu=64)
    s = Session(link)
    try:
        await s.ready()
        per.client.link_lost()
        await until(lambda: len(per.clients) == 2 and s.client.connected)
        dev.update(temp=50)
        await until(lambda: s.client.model.values["temp"] == 50)
    finally:
        await s.stop()


async def test_session_waits_for_an_advertisement_instead_of_spinning() -> None:
    _, per, link = setup(mtu=64)
    s = Session(link)
    try:
        await s.ready()
        link.is_present = False
        per.client.link_lost()
        await until(lambda: link.waits == 1)
        await asyncio.sleep(0.1)
        assert len(per.clients) == 1
        assert link.waits == 1
        assert s.client.state is ClientState.CONNECTING
        link.advertise()
        await until(lambda: len(per.clients) == 2 and s.client.connected)
    finally:
        await s.stop()


async def test_session_pin_and_token_over_ble() -> None:
    dev, _, link = setup(mtu=23)
    dev.pin = "1234"
    dev.tokens.add("ab" * 16)
    s = Session(link, token="ab" * 16)
    try:
        await s.ready()
        assert dev.sent_of("hello")[0]["tok"] == "ab" * 16
    finally:
        await s.stop()
