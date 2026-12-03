"""A Bluetooth config entry: setup and unload, entities, link loss, waiting for advertisements, what degrades."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.espface.const import DOMAIN
from custom_components.espface.diagnostics import async_get_config_entry_diagnostics
from tests.ble_fakes import ADDRESS, FakePeripheral
from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, advertise, entity, make_ble_entry, settle, state, until
from tests.ha.test_update import API, RELEASE, enable, poll, start_install

CAM = "http://192.168.1.60:81/stream"


@pytest.fixture(autouse=True)
def radio(fake_radio: FakePeripheral) -> FakePeripheral:
    return fake_radio


async def setup_ble(hass: HomeAssistant, token: str | None = None, *, seen: bool = True) -> MockConfigEntry:
    entry = make_ble_entry(token)
    entry.add_to_hass(hass)
    if seen:
        await advertise(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    return entry


async def test_setup_entities_and_unload(hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral) -> None:
    entry = await setup_ble(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", "temp").state == "42.5"
    assert state(hass, "switch", "pump").state == "off"
    assert device.sent_of("hello") == [{"t": "hello", "v": 1, "client": "hub"}]
    assert device.received[1:3] == [device.sent_of("time")[0], {"t": "page", "all": True}]
    assert len(peripheral.connected) == 1
    assert all(len(p) <= peripheral.mtu - 3 for p in peripheral.client.writes)

    reg = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, DEVICE_ID), entry.entry_id)
    assert reg is not None
    assert (dr.CONNECTION_BLUETOOTH, ADDRESS) in reg.connections
    assert reg.configuration_url is None
    assert reg.sw_version == "1.0.0"

    await hass.services.async_call("switch", "turn_on", {"entity_id": state(hass, "switch", "pump").entity_id}, blocking=True)
    await until(hass, lambda: state(hass, "switch", "pump").state == "on")
    assert {"t": "set", "id": "pump", "v": True} in device.received
    device.update(temp=55)
    await until(hass, lambda: state(hass, "sensor", "temp").state == "55")

    await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert peripheral.connected == []


async def test_not_in_range_retries_and_an_advertisement_brings_it_back(
    hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral
) -> None:
    entry = await setup_ble(hass, seen=False)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert peripheral.clients == []
    await advertise(hass)
    await until(hass, lambda: entry.state is ConfigEntryState.LOADED)
    await until(hass, lambda: state(hass, "sensor", "temp").state == "42.5")


async def test_link_loss_reconnects(hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral) -> None:
    await setup_ble(hass)
    peripheral.client.link_lost()
    await until(hass, lambda: len(peripheral.clients) == 2 and peripheral.client.is_connected)
    await until(hass, lambda: state(hass, "sensor", "temp").state == "42.5")
    device.update(temp=60)
    await until(hass, lambda: state(hass, "sensor", "temp").state == "60")


async def test_device_gone_waits_for_an_advertisement(hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral) -> None:
    entry = await setup_ble(hass)
    bluetooth.async_clear_advertisement_history(hass, ADDRESS)
    assert bluetooth.async_ble_device_from_address(hass, ADDRESS, connectable=True) is None
    peripheral.client.link_lost()
    await until(hass, lambda: state(hass, "sensor", "temp").state == STATE_UNAVAILABLE)
    await until(hass, lambda: getattr(entry.runtime_data.client.transport, "waiting", False))
    await asyncio.sleep(0.2)
    assert len(peripheral.clients) == 1
    await advertise(hass)
    await until(hass, lambda: len(peripheral.clients) == 2 and state(hass, "sensor", "temp").state == "42.5")
    assert entry.state is ConfigEntryState.LOADED


async def test_device_disconnects_a_busy_hub(hass: HomeAssistant, device: FakeDevice, peripheral: FakePeripheral) -> None:
    """A device with no free session slot drops the central; Home Assistant retries the setup later."""
    device.max_clients = 0
    entry = await setup_ble(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert peripheral.connected == []


async def test_rejected_token_starts_reauth(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = await setup_ble(hass, token="dead" * 8)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == SOURCE_REAUTH]
    assert len(flows) == 1


async def test_with_token(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = await setup_ble(hass, token="ab" * 16)
    assert entry.state is ConfigEntryState.LOADED
    assert device.sent_of("hello")[0]["tok"] == "ab" * 16


@pytest.fixture
def media_device(device: FakeDevice) -> FakeDevice:
    device.widgets += [
        {"id": "img", "ty": "image", "lbl": "Plan", "src": "/plan.png"},
        {"id": "img2", "ty": "image", "lbl": "Remote", "src": "https://example.com/a.png"},
        {"id": "img3", "ty": "image", "lbl": "Dot", "src": "data:image/png;base64,aGk="},
        {"id": "cam", "ty": "stream", "lbl": "Door cam", "src": CAM},
        {"id": "cam2", "ty": "stream", "lbl": "Local cam", "src": "/stream"},
    ]
    return device


async def test_relative_media_sources_are_unavailable(hass: HomeAssistant, media_device: FakeDevice) -> None:
    """No host to resolve a relative src against: those entities exist but are unavailable; absolute ones work."""
    await setup_ble(hass)
    assert state(hass, "image", "img").state == STATE_UNAVAILABLE
    assert entity(hass, "image", "img2").image_url == "https://example.com/a.png"
    assert state(hass, "image", "img2").state != STATE_UNAVAILABLE
    assert await entity(hass, "image", "img3").async_image() == b"hi"
    assert state(hass, "camera", "cam").state != STATE_UNAVAILABLE
    assert entity(hass, "camera", "cam").stream_url == CAM
    assert state(hass, "camera", "cam2").state == STATE_UNAVAILABLE
    # a prop that makes the source absolute brings the entity back
    media_device.push({"t": "prop", "id": "img", "p": {"src": "http://192.168.1.60/plan.png"}})
    await until(hass, lambda: state(hass, "image", "img").state != STATE_UNAVAILABLE)
    assert entity(hass, "image", "img").image_url == "http://192.168.1.60/plan.png"


async def test_diagnostics(hass: HomeAssistant, peripheral: FakePeripheral) -> None:
    entry = await setup_ble(hass)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["entry"]["data"]["transport"] == "ble"
    assert diag["entry"]["data"]["address"] == ADDRESS
    assert diag["device"]["transport"] == "ble"
    assert diag["device"]["ble"] == {"open": True, "payload": peripheral.mtu - 5, "write_response": True}


@pytest.fixture
def ota_device(device: FakeDevice) -> FakeDevice:
    device.caps = ["info", "otaurl"]
    device.info["repo"] = "acme/boiler"
    return device


async def test_firmware_update_with_ota_url(hass: HomeAssistant, ota_device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(API, json=RELEASE)
    entry = await setup_ble(hass)
    update = await enable(hass, entry)
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
    assert hass.states.get(update).attributes["supported_features"] == 5
    install = start_install(hass, update)

    def ota_url() -> list[dict[str, Any]]:
        return [m for m in ota_device.sent_of("sys") if m.get("cmd") == "ota.url"]

    await poll(lambda: bool(ota_url()))
    assert ota_url() == [{"t": "sys", "cmd": "ota.url", "url": RELEASE["assets"][0]["browser_download_url"]}]
    await poll(lambda: hass.states.get(update).attributes["in_progress"] is True)
    ota_device.push({"t": "sys", "cmd": "ota.done", "ok": True})
    await install
    await settle(hass)
    assert hass.states.get(update).attributes["in_progress"] is False
