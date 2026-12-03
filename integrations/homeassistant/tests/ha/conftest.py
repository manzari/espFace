"""Fixtures for Home Assistant tests: every connection goes to an in-memory FakeDevice."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.espface.client import BLE_SERVICE_UUID
from custom_components.espface.const import DOMAIN
from tests.ble_fakes import ADDRESS, FakePeripheral
from tests.fakes import FakeDevice

HOST = "192.168.1.50"
DEVICE_ID = "a1b2c3"
# The adapter that pytest-homeassistant-custom-component's enable_bluetooth fixture sets up.
ADAPTER = "00:00:00:00:00:01"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    return


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice()


@pytest.fixture(autouse=True)
def fake_network(device: FakeDevice) -> Generator[FakeDevice]:
    """Route both the config flow and the runtime client to the fake; fast reconnects and settle."""
    make = lambda *_: device.transport()  # noqa: E731
    with (
        patch("custom_components.espface.device.create_transport", side_effect=make),
        patch("custom_components.espface.config_flow.create_transport", side_effect=make),
        patch("custom_components.espface.client.session.backoff_delay", return_value=0.02),
        patch("custom_components.espface.client.session.PAGE_ALL_SETTLE", 0.05),
        patch("custom_components.espface.device.SETUP_TIMEOUT", 1.0),
    ):
        yield device


def make_entry(token: str | None = None, **data: Any) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Fake boiler",
        data={"host": HOST, "port": 80, "id": DEVICE_ID, "name": "Fake boiler", "token": token, **data},
    )


def make_ble_entry(token: str | None = None, address: str = ADDRESS) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_ID,
        title="Fake boiler",
        data={"transport": "ble", "address": address, "id": DEVICE_ID, "name": "Fake boiler", "token": token},
    )


async def setup_entry(hass: HomeAssistant, token: str | None = None, entry: MockConfigEntry | None = None) -> MockConfigEntry:
    entry = entry or make_entry(token)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    return entry


# ---- Bluetooth: HA's Bluetooth manager with a mocked adapter, the radio replaced by tests/ble_fakes.py ----


@pytest.fixture
def peripheral(device: FakeDevice) -> FakePeripheral:
    return FakePeripheral(device, mtu=185)


@pytest.fixture
def fake_radio(enable_bluetooth: None, peripheral: FakePeripheral) -> Generator[FakePeripheral]:
    """bleak-retry-connector's establish_connection connects to the fake peripheral."""

    async def connect(_cls: Any, ble_device: Any, _name: str, disconnected_callback: Any = None, **_kw: Any) -> Any:
        assert ble_device.address == ADDRESS
        return peripheral.connect(disconnected_callback)

    with (
        patch("custom_components.espface.ble.establish_connection", side_effect=connect),
        patch("custom_components.espface.device.BLE_SETUP_TIMEOUT", 1.0),
    ):
        yield peripheral


def service_info(
    address: str = ADDRESS, name: str = "Fake boiler", uuids: tuple[str, ...] = (BLE_SERVICE_UUID,), connectable: bool = True
) -> BluetoothServiceInfoBleak:
    adv = AdvertisementData(
        local_name=name, manufacturer_data={}, service_data={}, service_uuids=list(uuids), tx_power=-127, rssi=-60, platform_data=()
    )
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-60,
        manufacturer_data={},
        service_data={},
        service_uuids=list(uuids),
        source=ADAPTER,
        device=BLEDevice(address, name, {}),
        advertisement=adv,
        connectable=connectable,
        time=time.monotonic(),
        tx_power=-127,
    )


async def advertise(hass: HomeAssistant, info: BluetoothServiceInfoBleak | None = None) -> None:
    """One advertisement as the local adapter would report it; may start a Bluetooth discovery flow."""
    bluetooth.async_get_advertisement_callback(hass)(info or service_info())
    await settle(hass)


def eid(hass: HomeAssistant, domain: str, key: str) -> str | None:
    """Entity id of the entity with unique id `<device>_<key>`."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{DEVICE_ID}_{key}")


def state(hass: HomeAssistant, domain: str, key: str) -> State:
    entity_id = eid(hass, domain, key)
    assert entity_id, f"no {domain} entity for {key}"
    st = hass.states.get(entity_id)
    assert st is not None, entity_id
    return st


def entity(hass: HomeAssistant, domain: str, key: str) -> Any:
    """The entity object, for attributes that do not show in the state."""
    return hass.data["entity_components"][domain].get_entity(eid(hass, domain, key))


async def settle(hass: HomeAssistant) -> None:
    for _ in range(3):
        await asyncio.sleep(0)
        await hass.async_block_till_done()


async def until(hass: HomeAssistant, cond: Callable[[], bool], timeout: float = 3.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.01)
            await hass.async_block_till_done()
