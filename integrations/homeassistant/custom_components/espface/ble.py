"""Bluetooth LE through Home Assistant's Bluetooth stack: local adapters and ESPHome Bluetooth proxies."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from .client import BLE_SERVICE_UUID, BleLink, BleTransport, TransportClosed, read_ble_info
from .client.ble import CONNECT_TIMEOUT
from .const import CONF_TRANSPORT, TRANSPORT_WS

CONNECT_ATTEMPTS = 3


def entry_transport(data: Mapping[str, Any]) -> str:
    """Transport of a config entry; entries from before Bluetooth support have no key and use WebSocket."""
    return data.get(CONF_TRANSPORT, TRANSPORT_WS)


def same_address(a: str | None, b: str | None) -> bool:
    return bool(a) and bool(b) and str(a).upper() == str(b).upper()


def is_espface(info: bluetooth.BluetoothServiceInfoBleak) -> bool:
    return BLE_SERVICE_UUID in (uuid.lower() for uuid in info.service_uuids)


def visible_devices(hass: HomeAssistant) -> list[bluetooth.BluetoothServiceInfoBleak]:
    """Connectable espFace devices Home Assistant currently sees."""
    return [info for info in bluetooth.async_discovered_service_info(hass, connectable=True) if is_espface(info)]


def scanner_count(hass: HomeAssistant) -> int:
    return bluetooth.async_scanner_count(hass, connectable=True)


class HaBleLink(BleLink):
    """Finds a connectable path to one address and connects with bleak-retry-connector."""

    def __init__(self, hass: HomeAssistant, address: str, name: str) -> None:
        self.hass = hass
        self.address = address
        self.name = name

    def _device(self) -> BLEDevice | None:
        return bluetooth.async_ble_device_from_address(self.hass, self.address, connectable=True)

    def present(self) -> bool:
        return self._device() is not None

    async def wait_present(self) -> None:
        seen = self.hass.loop.create_future()

        @callback
        def _seen(_info: bluetooth.BluetoothServiceInfoBleak, _change: bluetooth.BluetoothChange) -> None:
            if not seen.done():
                seen.set_result(None)

        cancel = bluetooth.async_register_callback(
            self.hass,
            _seen,
            bluetooth.BluetoothCallbackMatcher(address=self.address, connectable=True),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
        try:
            while not self.present():
                await seen
                seen = self.hass.loop.create_future()
        finally:
            cancel()

    async def connect(self, on_disconnect: Callable[[], None]) -> BleakClient:
        device = self._device()
        if device is None:
            raise TransportClosed(f"{self.address} is not in range of a connectable Bluetooth adapter or proxy")
        return await establish_connection(
            BleakClientWithServiceCache,
            device,
            self.name,
            disconnected_callback=lambda _client: on_disconnect(),
            max_attempts=CONNECT_ATTEMPTS,
            ble_device_callback=lambda: self._device() or device,
        )


def create_ble_transport(
    hass: HomeAssistant, address: str, name: str, *, wait: bool = True, connect_timeout: float = CONNECT_TIMEOUT
) -> BleTransport:
    return BleTransport(HaBleLink(hass, address, name), wait=wait, connect_timeout=connect_timeout)


async def async_read_info(hass: HomeAssistant, address: str, name: str, timeout: float) -> tuple[str, str] | None:
    """Name and device id from the INFO characteristic, or None when the device cannot be read."""
    try:
        return await read_ble_info(HaBleLink(hass, address, name), timeout)
    except TransportClosed:
        return None
