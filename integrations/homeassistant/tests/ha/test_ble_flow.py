"""Config flow over Bluetooth: discovery, the user's Bluetooth pick, PIN, already configured either way, reauth, reconfigure."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from ipaddress import ip_address
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.espface.const import DOMAIN
from tests.ble_fakes import ADDRESS, FakePeripheral
from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, HOST, advertise, make_ble_entry, make_entry, service_info, until

BLE_DATA = {"transport": "ble", "address": ADDRESS, "id": DEVICE_ID, "name": "Fake boiler", "token": None}


@pytest.fixture(autouse=True)
async def no_setup(hass: HomeAssistant, fake_radio: FakePeripheral) -> AsyncGenerator[AsyncMock]:
    with (
        patch("custom_components.espface.async_setup_entry", return_value=True) as mock,
        patch("custom_components.espface.async_unload_entry", return_value=True),
    ):
        yield mock
        for entry in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)


def flows(hass: HomeAssistant, source: str = config_entries.SOURCE_BLUETOOTH) -> list[dict[str, Any]]:
    return [f for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN) if f["context"]["source"] == source]


async def discover(hass: HomeAssistant) -> dict[str, Any]:
    """Advertise; the matcher starts the discovery flow. Returns its confirm form."""
    await advertise(hass)
    await until(hass, lambda: bool(flows(hass)))
    return await hass.config_entries.flow.async_configure(flows(hass)[0]["flow_id"])


async def discover_again(hass: HomeAssistant) -> dict[str, Any]:
    """Advertise (that discovery runs to its end), then one more discovery of the same device."""
    await advertise(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info())


async def test_advertisement_starts_discovery(hass: HomeAssistant, peripheral: FakePeripheral) -> None:
    """The manifest matcher (service UUID, connectable) picks the device up; the flow reads INFO for the device id."""
    await advertise(hass, service_info(address="AA:BB:CC:DD:EE:99", uuids=("0000180f-0000-1000-8000-00805f9b34fb",)))
    assert flows(hass) == []
    await advertise(hass)
    await until(hass, lambda: bool(flows(hass)))
    (flow,) = flows(hass)
    assert flow["step_id"] == "bluetooth_confirm"
    assert flow["context"]["unique_id"] == DEVICE_ID
    assert flow["context"]["title_placeholders"] == {"name": "Fake boiler"}
    assert peripheral.client.reads == 1
    assert not peripheral.client.is_connected


async def test_discovery_confirm_and_create(hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral) -> None:
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    assert result["description_placeholders"] == {"name": "Fake boiler", "address": ADDRESS}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Fake boiler"
    assert result["data"] == BLE_DATA
    assert result["result"].unique_id == DEVICE_ID
    assert device.sent_of("hello") == [{"t": "hello", "v": 1, "client": "hub"}]
    assert not peripheral.connected


async def test_discovery_with_pin(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    result = await discover(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "0000"})
    assert result["errors"] == {"base": "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["token"] in device.tokens
    assert result["data"]["transport"] == "ble"


async def test_discovery_without_info_still_confirms(hass: HomeAssistant, peripheral: FakePeripheral) -> None:
    """INFO unreadable (busy or gone for a moment): the card shows with the advertised name, the probe finds the id."""
    peripheral.info = False
    result = await discover(hass)
    assert result["step_id"] == "bluetooth_confirm"
    assert hass.config_entries.flow.async_get(result["flow_id"])["context"].get("unique_id") is None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DEVICE_ID


async def test_discovery_confirm_cannot_connect(hass: HomeAssistant, peripheral: FakePeripheral, device: FakeDevice) -> None:
    result = await discover(hass)
    device.refuse = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "cannot_connect"}
    device.refuse = False
    device.max_clients = 0
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "busy"}


async def test_discovery_of_a_device_known_over_websocket_aborts(hass: HomeAssistant) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    result = await discover_again(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {"host": HOST, "port": 80, "id": DEVICE_ID, "name": "Fake boiler", "token": None}


async def test_discovery_of_a_known_address_aborts_without_connecting(hass: HomeAssistant, peripheral: FakePeripheral) -> None:
    make_ble_entry().add_to_hass(hass)
    result = await discover_again(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert peripheral.clients == []


async def test_discovery_updates_the_address_of_a_bluetooth_entry(hass: HomeAssistant) -> None:
    entry = make_ble_entry(address="AA:BB:CC:DD:EE:02")
    entry.add_to_hass(hass)
    result = await discover_again(hass)
    assert result["reason"] == "already_configured"
    assert entry.data["address"] == ADDRESS
    assert "host" not in entry.data


async def test_zeroconf_of_a_device_known_over_bluetooth_aborts(hass: HomeAssistant) -> None:
    entry = make_ble_entry()
    entry.add_to_hass(hass)
    info = ZeroconfServiceInfo(
        ip_address=ip_address("192.168.1.77"),
        ip_addresses=[ip_address("192.168.1.77")],
        port=8080,
        hostname="boiler.local.",
        type="_espface._tcp.local.",
        name="Fake boiler._espface._tcp.local.",
        properties={"id": DEVICE_ID, "name": "Fake boiler", "v": "1"},
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=info)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert dict(entry.data) == BLE_DATA


async def test_user_menu_and_network_path(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["network", "ble"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "network"})
    assert result["step_id"] == "network"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": HOST, "port": 80})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": HOST, "port": 80, "id": DEVICE_ID, "name": "Fake boiler", "token": None}


async def test_user_picks_a_bluetooth_device(hass: HomeAssistant, device: FakeDevice) -> None:
    await advertise(hass)
    await advertise(hass, service_info(address="AA:BB:CC:DD:EE:99", name="Heart rate", uuids=("0000180d-0000-1000-8000-00805f9b34fb",)))
    await until(hass, lambda: len(flows(hass)) == 1)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    assert result["step_id"] == "ble"
    schema = result["data_schema"].schema["address"]
    assert schema.container == {ADDRESS: f"Fake boiler ({ADDRESS})"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == BLE_DATA
    await hass.async_block_till_done()
    assert flows(hass) == []


async def test_user_bluetooth_pin(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    await advertise(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["token"] in device.tokens


async def test_user_bluetooth_without_devices(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_user_bluetooth_hides_configured_addresses(hass: HomeAssistant) -> None:
    make_ble_entry().add_to_hass(hass)
    await advertise(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    assert result["reason"] == "no_devices_found"


async def test_user_bluetooth_device_known_over_websocket(hass: HomeAssistant) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    await advertise(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert "address" not in entry.data
    assert entry.data["host"] == HOST


async def test_user_bluetooth_device_gone(hass: HomeAssistant, device: FakeDevice) -> None:
    await advertise(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ble"})
    device.refuse = True
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_reauth_over_bluetooth(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_ble_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    await advertise(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1111"})
    assert result["errors"] == {"base": "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] in device.tokens
    assert entry.data["address"] == ADDRESS


async def test_reauth_over_bluetooth_out_of_range(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_ble_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_reconfigure_bluetooth_entry(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_ble_entry(token="ab" * 16)
    entry.add_to_hass(hass)
    await advertise(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure_ble"
    assert result["description_placeholders"] == {"name": "Fake boiler", "address": ADDRESS}
    assert set(result["data_schema"].schema["address"].container) == {ADDRESS}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["token"] == "ab" * 16
    assert "host" not in entry.data


async def test_reconfigure_bluetooth_entry_needs_pin(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_ble_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    await advertise(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["token"] in device.tokens


async def test_reconfigure_bluetooth_other_device(hass: HomeAssistant, device: FakeDevice) -> None:
    device.id = "ffeedd"
    entry = make_ble_entry()
    entry.add_to_hass(hass)
    await advertise(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
