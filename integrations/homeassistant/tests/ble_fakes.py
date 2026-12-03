"""Fake GATT layer: a FakeDevice behind the espFace GATT service, chunked and reassembled like the firmware."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from bleak.exc import BleakError

from custom_components.espface.client import BleLink, TransportClosed
from custom_components.espface.client.ble import INFO_UUID, RX_UUID, SERVICE_UUID, TX_UUID
from custom_components.espface.client.ble_framer import BleChunker, BleFeed, BleReassembler
from tests.fakes import FakeDevice, FakeTransport

ADDRESS = "AA:BB:CC:DD:EE:01"


class FakeChar:
    def __init__(self, uuid: str, properties: list[str], peripheral: FakePeripheral) -> None:
        self.uuid = uuid
        self.properties = properties
        self._peripheral = peripheral

    @property
    def max_write_without_response_size(self) -> int:
        return self._peripheral.mtu - 3


class FakeService:
    def __init__(self, uuid: str, chars: list[FakeChar]) -> None:
        self.uuid = uuid
        self.chars = chars

    def get_characteristic(self, uuid: str) -> FakeChar | None:
        return next((c for c in self.chars if c.uuid == uuid), None)


class FakeServices:
    def __init__(self, services: list[FakeService]) -> None:
        self.services = services

    def get_service(self, uuid: str) -> FakeService | None:
        return next((s for s in self.services if s.uuid == uuid), None)


class FakeBleConn(FakeTransport):
    """Device side of one central: what the device sends is chunked into notifications at the current MTU."""

    def __init__(self, device: FakeDevice, gatt: FakeGattClient) -> None:
        super().__init__(device)
        self.gatt = gatt
        self.chunker = BleChunker(gatt.peripheral.mtu)
        self.reassembler = BleReassembler()

    def deliver(self, msg: dict[str, Any]) -> None:
        if self.closed:
            return
        self.chunker.set_mtu(self.gatt.peripheral.mtu)
        for pkt in self.chunker.chunk(json.dumps(msg).encode()):
            self.gatt.notify(pkt)

    def drop(self) -> None:
        if not self.closed:
            self.closed = True
            self.authed = False
            self.gatt.link_lost()


class FakeGattClient:
    """The part of bleak.BleakClient that BleTransport uses."""

    def __init__(self, peripheral: FakePeripheral, disconnected_callback: Callable[[Any], None] | None) -> None:
        self.peripheral = peripheral
        self._disconnected_callback = disconnected_callback
        self.is_connected = True
        self.subscribed: Callable[[Any, bytearray], None] | None = None
        self.writes: list[bytes] = []
        self.responses: list[bool] = []
        self.unsubscribed_drops = 0
        self.reads = 0
        self.fail_writes: BaseException | None = None
        self.hold_notify = False
        self.held: list[bytes] = []
        p = peripheral
        chars = [FakeChar(RX_UUID, list(p.rx_properties), p), FakeChar(TX_UUID, ["notify"], p)]
        if p.info:
            chars.append(FakeChar(INFO_UUID, ["read"], p))
        self.services = FakeServices([FakeService(SERVICE_UUID, chars)] if p.service else [])
        self.conn = FakeBleConn(p.device, self)
        p.device.connections.append(self.conn)

    # ---- bleak API -------------------------------------------------------------

    async def start_notify(self, char: FakeChar, callback: Callable[[Any, bytearray], None]) -> None:
        if not self.is_connected:
            raise BleakError("Not connected")
        assert char.uuid == TX_UUID
        self.subscribed = callback

    async def write_gatt_char(self, char: FakeChar, data: bytes, response: bool | None = None) -> None:
        if not self.is_connected:
            raise BleakError("Not connected")
        if self.fail_writes is not None:
            raise self.fail_writes
        assert char.uuid == RX_UUID
        # ATT: one write carries at most MTU - 3 bytes.
        assert len(data) <= self.peripheral.mtu - 3, f"{len(data)} bytes over MTU {self.peripheral.mtu}"
        self.writes.append(bytes(data))
        self.responses.append(bool(response))
        if self.peripheral.write_delay:
            await asyncio.sleep(self.peripheral.write_delay)
        result = self.conn.reassembler.feed(data)
        if result is BleFeed.MESSAGE and self.conn.reassembler.message is not None:
            self.conn.dev.handle(self.conn, json.loads(self.conn.reassembler.message))
        elif result is BleFeed.OVERSIZE:
            self.conn.deliver({"t": "err", "code": 2, "msg": "message too large"})

    async def read_gatt_char(self, char: FakeChar) -> bytearray:
        if not self.is_connected:
            raise BleakError("Not connected")
        self.reads += 1
        assert char.uuid == INFO_UUID
        return bytearray(self.peripheral.device.name.encode() + b"\0" + self.peripheral.device.id.encode())

    async def disconnect(self) -> None:
        self.link_lost()

    # ---- test side --------------------------------------------------------------

    def notify(self, pkt: bytes) -> None:
        """One notification; the firmware drops notifications to a central that has not subscribed."""
        if not self.is_connected:
            return
        if self.subscribed is None:
            self.unsubscribed_drops += 1
            return
        if self.hold_notify:
            self.held.append(pkt)
            return
        self.subscribed(None, bytearray(pkt))

    def release(self, count: int | None = None) -> None:
        """Deliver held notifications, all or the first `count`."""
        pkts, self.held = (self.held, []) if count is None else (self.held[:count], self.held[count:])
        for pkt in pkts:
            if self.is_connected and self.subscribed is not None:
                self.subscribed(None, bytearray(pkt))

    def link_lost(self) -> None:
        if not self.is_connected:
            return
        self.is_connected = False
        self.conn.closed = True
        self.conn.authed = False
        if self._disconnected_callback is not None:
            self._disconnected_callback(self)


class FakePeripheral:
    """An espFace device's GATT server; every connect() is one central with its own counters."""

    def __init__(
        self,
        device: FakeDevice,
        *,
        mtu: int = 23,
        rx_properties: tuple[str, ...] = ("write", "write-without-response"),
        service: bool = True,
        info: bool = True,
    ) -> None:
        self.device = device
        self.mtu = mtu
        self.rx_properties = rx_properties
        self.service = service
        self.info = info
        self.fail: BaseException | None = None
        self.write_delay = 0.0
        self.clients: list[FakeGattClient] = []

    @property
    def client(self) -> FakeGattClient:
        return self.clients[-1]

    @property
    def connected(self) -> list[FakeGattClient]:
        return [c for c in self.clients if c.is_connected]

    def connect(self, disconnected_callback: Callable[[Any], None] | None = None) -> FakeGattClient:
        if self.fail is not None:
            raise self.fail
        if self.device.refuse:
            raise BleakError("le-connection-abort-by-local")
        client = FakeGattClient(self, disconnected_callback)
        self.clients.append(client)
        return client


class FakeLink(BleLink):
    """BleLink for client tests: presence is a flag, advertise() ends a wait."""

    def __init__(self, peripheral: FakePeripheral, present: bool = True) -> None:
        self.peripheral = peripheral
        self.is_present = present
        self.waits = 0
        self._seen = asyncio.Event()

    def present(self) -> bool:
        return self.is_present

    async def wait_present(self) -> None:
        self.waits += 1
        self._seen.clear()
        while not self.is_present:
            await self._seen.wait()
            self._seen.clear()

    def advertise(self) -> None:
        self.is_present = True
        self._seen.set()

    async def connect(self, on_disconnect: Callable[[], None]) -> FakeGattClient:
        if not self.is_present:
            raise TransportClosed("not in range")
        return self.peripheral.connect(lambda _client: on_disconnect())
