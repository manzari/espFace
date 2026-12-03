"""Bluetooth LE transport (PROTOCOL.md 2): GATT service ea00, framed writes to RX ea01, notifications from TX ea02.

The host's Bluetooth stack is injected as a BleLink, so this module needs bleak types but no Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ClassVar

from bleak.exc import BleakError

from .ble_framer import MAX_MTU, MIN_MTU, BleChunker, BleFeed, BleReassembler
from .transport import Transport, TransportClosed

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

_LOGGER = logging.getLogger(__name__)

SERVICE_UUID = "0000ea00-0000-1000-8000-00805f9b34fb"
RX_UUID = "0000ea01-0000-1000-8000-00805f9b34fb"
TX_UUID = "0000ea02-0000-1000-8000-00805f9b34fb"
INFO_UUID = "0000ea03-0000-1000-8000-00805f9b34fb"

# Largest device message reassembled, as in the app's BleTransport; the `ui` is the only big one.
MAX_D2C = 65536
CONNECT_TIMEOUT = 60.0
GATT_TIMEOUT = 10.0
_LINK_ERRORS = (BleakError, OSError, EOFError)
_CLOSED = object()


class BleLink(ABC):
    """How to reach one peripheral with the host's Bluetooth stack (adapters, proxies)."""

    @abstractmethod
    def present(self) -> bool:
        """Whether a connectable path to the device exists right now."""

    @abstractmethod
    async def wait_present(self) -> None:
        """Return once the device advertises on a connectable path."""

    @abstractmethod
    async def connect(self, on_disconnect: Callable[[], None]) -> BleakClient:
        """A connected client with services resolved; on_disconnect fires once the link drops. Raises on failure."""


def parse_ble_info(data: bytes | bytearray) -> tuple[str, str] | None:
    """The INFO characteristic: UTF-8 name, one NUL byte, device id."""
    name, nul, rest = bytes(data).partition(b"\0")
    device_id = rest.decode("utf-8", "replace").strip()
    if not nul or not device_id:
        return None
    return name.decode("utf-8", "replace"), device_id


def _characteristic(client: BleakClient, uuid: str) -> BleakGATTCharacteristic | None:
    service = client.services.get_service(SERVICE_UUID)
    return service.get_characteristic(uuid) if service is not None else None


async def _disconnect(client: BleakClient) -> None:
    with contextlib.suppress(*_LINK_ERRORS, TimeoutError):
        async with asyncio.timeout(GATT_TIMEOUT):
            await client.disconnect()


async def read_ble_info(link: BleLink, timeout: float = GATT_TIMEOUT) -> tuple[str, str] | None:
    """Connect, read INFO (name and id) without opening a protocol session, disconnect. Raises TransportClosed."""
    try:
        async with asyncio.timeout(timeout):
            client = await link.connect(lambda: None)
            try:
                char = _characteristic(client, INFO_UUID)
                return parse_ble_info(await client.read_gatt_char(char)) if char is not None else None
            finally:
                await _disconnect(client)
    except TimeoutError as err:
        raise TransportClosed("reading the device info timed out") from err
    except _LINK_ERRORS as err:
        raise TransportClosed(str(err) or type(err).__name__) from err


class BleTransport(Transport):
    """One GATT connection: subscribe TX, write RX in `[seq][flags][payload]` packets that fit one ATT value at the
    live MTU, reassemble notifications into text messages. No binary frames, so no OTA push (PROTOCOL.md 4.14).

    A dead link shows as a disconnect (BLE supervision timeout), so the session applies no idle timeout.
    Writes use write-with-response when RX offers it: acknowledged and flow-controlled, also through proxies.
    """

    detects_loss: ClassVar[bool] = True

    def __init__(
        self,
        link: BleLink,
        *,
        wait: bool = True,
        max_message: int = MAX_D2C,
        connect_timeout: float = CONNECT_TIMEOUT,
        gatt_timeout: float = GATT_TIMEOUT,
    ) -> None:
        self._link = link
        self._wait = wait
        self._connect_timeout = connect_timeout
        self._gatt_timeout = gatt_timeout
        self._tx = BleChunker()
        self._rx = BleReassembler(cap=max_message)
        self._inbox: asyncio.Queue[Any] = asyncio.Queue()
        self._lock = asyncio.Lock()
        self._client: BleakClient | None = None
        self._rx_char: BleakGATTCharacteristic | None = None
        self._response = True
        self._lost: str | None = None
        self.waiting = False

    @property
    def is_open(self) -> bool:
        return self._client is not None and self._lost is None

    @property
    def payload_max(self) -> int:
        return self._tx.payload_max

    def describe(self) -> dict[str, Any]:
        return {"open": self.is_open, "payload": self._tx.payload_max, "write_response": self._response}

    async def connect(self) -> None:
        if not self._link.present():
            if not self._wait:
                raise TransportClosed("no Bluetooth adapter or proxy can reach the device")
            _LOGGER.debug("device not in range, waiting for an advertisement")
            self.waiting = True
            try:
                await self._link.wait_present()
            finally:
                self.waiting = False
        try:
            async with asyncio.timeout(self._connect_timeout):
                client = await self._link.connect(self._on_disconnect)
        except TimeoutError as err:
            raise TransportClosed("connect timed out") from err
        except _LINK_ERRORS as err:
            raise TransportClosed(str(err) or type(err).__name__) from err
        self._client = client
        try:
            rx, tx = _characteristic(client, RX_UUID), _characteristic(client, TX_UUID)
            if rx is None or tx is None:
                raise TransportClosed("the device has no espFace GATT service")
            self._rx_char = rx
            self._response = "write" in rx.properties
            self._tx.fit(self._max_value())
            async with asyncio.timeout(self._gatt_timeout):
                await client.start_notify(tx, self._on_notify)
            if self._lost is not None:
                raise TransportClosed(self._lost)
        except TransportClosed:
            await self.close()
            raise
        except (*_LINK_ERRORS, TimeoutError) as err:
            await self.close()
            raise TransportClosed(f"subscribing failed: {err}") from err

    def _max_value(self) -> int:
        """ATT MTU - 3: bleak reports it per characteristic on BlueZ 5.62+ and on proxies (mtu_size is 23 on BlueZ)."""
        size = self._rx_char.max_write_without_response_size if self._rx_char is not None else 0
        return min(max(size, MIN_MTU - 3), MAX_MTU - 3)

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        if self._lost is not None:
            return
        result = self._rx.feed(data)
        if result is BleFeed.MESSAGE and self._rx.message is not None:
            self._inbox.put_nowait(self._rx.message.decode("utf-8", "replace"))
        elif result is BleFeed.OVERSIZE:
            _LOGGER.warning("dropped a device message larger than %d bytes", self._rx.cap)
        elif result is BleFeed.DROPPED:
            _LOGGER.debug("chunk gap, partial message dropped")

    def _on_disconnect(self) -> None:
        self._mark_lost("device disconnected")

    def _mark_lost(self, reason: str) -> None:
        if self._lost is None:
            self._lost = reason
            self._inbox.put_nowait(_CLOSED)

    async def send(self, text: str) -> None:
        data = text.encode("utf-8")
        async with self._lock:
            client, rx = self._client, self._rx_char
            if client is None or rx is None or self._lost is not None:
                raise TransportClosed(self._lost or "not connected")
            self._tx.fit(self._max_value())
            try:
                for pkt in self._tx.chunk(data):
                    async with asyncio.timeout(self._gatt_timeout):
                        await client.write_gatt_char(rx, pkt, response=self._response)
            except (*_LINK_ERRORS, TimeoutError) as err:
                self._mark_lost(f"write failed: {err or type(err).__name__}")
                raise TransportClosed(self._lost) from err

    async def recv(self, timeout: float | None) -> str:
        if self._client is None and self._inbox.empty():
            raise TransportClosed(self._lost or "not connected")
        async with asyncio.timeout(timeout):
            item = await self._inbox.get()
        if item is _CLOSED:
            self._inbox.put_nowait(_CLOSED)
            raise TransportClosed(self._lost or "closed")
        return item

    async def close(self) -> None:
        self._mark_lost("closed")
        client, self._client = self._client, None
        if client is not None:
            await _disconnect(client)
