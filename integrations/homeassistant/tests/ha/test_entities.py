"""Entities from the `ui` message: mapping per type, values, commands, props, rebuilds and availability."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.espface.const import DOMAIN
from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, settle, setup_entry, until

WIDGETS: list[dict[str, Any]] = [
    {"id": "main", "ty": "page", "lbl": "Main"},
    {"id": "g1", "ty": "gauge", "lbl": "Temperature", "unit": "°C", "min": 0, "max": 120},
    {"id": "p1", "ty": "progress", "lbl": "Tank", "min": 0, "max": 100},
    {"id": "l1", "ty": "label", "lbl": "Supply", "unit": "V"},
    {"id": "l2", "ty": "label", "lbl": "Status"},
    {"id": "l3", "ty": "label"},
    {"id": "d1", "ty": "display", "lbl": "Meter", "unit": "kWh"},
    {"id": "d2", "ty": "display", "lbl": "Humidity", "unit": "%"},
    {"id": "s1", "ty": "switch", "lbl": "Pump"},
    {"id": "s2", "ty": "switch", "lbl": "Door", "ro": True},
    {"id": "led1", "ty": "led", "lbl": "OK"},
    {"id": "led2", "ty": "led", "lbl": "Color", "rgb": True},
    {"id": "led3", "ty": "led", "lbl": "Dark", "rgb": True},
    {"id": "sl", "ty": "slider", "lbl": "Target", "min": 20, "max": 90, "step": 0.5, "unit": "°C"},
    {"id": "sl2", "ty": "slider", "lbl": "Valve", "ro": True},
    {"id": "n1", "ty": "number", "lbl": "Cycles", "min": 0, "max": 10},
    {"id": "sel", "ty": "select", "lbl": "Mode", "opts": ["A", "A", "B"]},
    {"id": "sel2", "ty": "select", "lbl": "Stage", "opts": ["Idle", "Heat"], "ro": True},
    {"id": "t1", "ty": "text", "lbl": "Name", "maxlen": 32, "re": "^[A-Za-z ]*$"},
    {"id": "t2", "ty": "text", "lbl": "Password", "maxlen": 64, "secret": True},
    {"id": "t3", "ty": "text", "lbl": "Serial", "ro": True},
    {"id": "ta", "ty": "textarea", "lbl": "Notes", "maxlen": 512},
    {"id": "b1", "ty": "button", "lbl": "Reset"},
    {"id": "b2", "ty": "button", "lbl": "Horn", "hold": True},
    {"id": "ch", "ty": "chart", "lbl": "History", "series": [{"id": "a"}]},
    {"id": "joy", "ty": "joystick", "lbl": "Joy"},
    {"id": "col", "ty": "color", "lbl": "Light"},
    {"id": "hdr", "ty": "header", "lbl": "Header"},
]
VALUES: dict[str, Any] = {
    "g1": 21.5,
    "p1": 70,
    "l1": 3.3,
    "l2": "hello",
    "l3": 21.5,
    "d1": 12.25,
    "d2": 40,
    "s1": False,
    "s2": True,
    "led1": True,
    "led2": 0xFF8800,
    "led3": 0,
    "sl": 60,
    "sl2": 33,
    "n1": 3,
    "sel": 1,
    "sel2": 0,
    "t1": "Boiler",
    "t2": "hunter2",
    "t3": "SN1",
    "ta": "line",
    "joy": [0, 0],
    "col": 0xFF0000,
}


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice(widgets=WIDGETS, values=VALUES, caps=["info", "reboot"])


def eid(hass: HomeAssistant, domain: str, wid: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{DEVICE_ID}_{wid}")


def state(hass: HomeAssistant, domain: str, wid: str) -> Any:
    entity_id = eid(hass, domain, wid)
    assert entity_id, f"no {domain} entity for {wid}"
    st = hass.states.get(entity_id)
    assert st is not None, entity_id
    return st


async def test_mapping_per_type(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED

    g1 = state(hass, "sensor", "g1")
    assert g1.entity_id == "sensor.fake_boiler_temperature"
    assert g1.state == "21.5"
    assert g1.attributes["unit_of_measurement"] == "°C"
    assert g1.attributes["device_class"] == "temperature"
    assert g1.attributes["state_class"] == "measurement"
    p1 = state(hass, "sensor", "p1")
    assert p1.state == "70"
    assert "device_class" not in p1.attributes
    assert p1.attributes["state_class"] == "measurement"
    assert state(hass, "sensor", "l1").attributes["device_class"] == "voltage"
    l2 = state(hass, "sensor", "l2")
    assert l2.state == "hello"
    assert "state_class" not in l2.attributes
    l3 = state(hass, "sensor", "l3")
    assert l3.state == "21.5"
    assert l3.name == "Fake boiler l3"
    d1 = state(hass, "sensor", "d1")
    assert d1.attributes["device_class"] == "energy"
    assert d1.attributes["state_class"] == "total"
    d2 = state(hass, "sensor", "d2")
    assert d2.attributes["unit_of_measurement"] == "%"
    assert "device_class" not in d2.attributes

    assert state(hass, "switch", "s1").state == STATE_OFF
    assert eid(hass, "switch", "s2") is None
    assert state(hass, "binary_sensor", "s2").state == STATE_ON
    assert state(hass, "binary_sensor", "led1").state == STATE_ON
    led2 = state(hass, "binary_sensor", "led2")
    assert led2.state == STATE_ON
    assert led2.attributes["rgb_color"] == [255, 136, 0]
    assert state(hass, "binary_sensor", "led3").state == STATE_OFF

    sl = state(hass, "number", "sl")
    assert sl.state == "60"
    assert sl.attributes["mode"] == "slider"
    assert (sl.attributes["min"], sl.attributes["max"], sl.attributes["step"]) == (20, 90, 0.5)
    assert sl.attributes["unit_of_measurement"] == "°C"
    assert eid(hass, "number", "sl2") is None
    assert state(hass, "sensor", "sl2").state == "33"
    n1 = state(hass, "number", "n1")
    assert n1.attributes["mode"] == "box"
    assert n1.attributes["step"] == 1

    sel = state(hass, "select", "sel")
    assert sel.attributes["options"] == ["A", "A 2", "B"]
    assert sel.state == "A 2"
    sel2 = state(hass, "sensor", "sel2")
    assert sel2.attributes["device_class"] == "enum"
    assert sel2.attributes["options"] == ["Idle", "Heat"]
    assert sel2.state == "Idle"

    t1 = state(hass, "text", "t1")
    assert t1.state == "Boiler"
    assert t1.attributes["max"] == 32
    assert t1.attributes["pattern"] == "^[A-Za-z ]*$"
    assert state(hass, "text", "ta").attributes["max"] == 255
    assert state(hass, "sensor", "t3").state == "SN1"
    assert state(hass, "button", "b1").state == STATE_UNKNOWN

    ent_reg = er.async_get(hass)
    widget_uids = {e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)}
    for wid in ("t2", "ch", "joy", "col", "hdr", "main"):
        assert f"{DEVICE_ID}_{wid}" not in widget_uids
    assert all("hunter2" not in str(s.state) for s in hass.states.async_all())


async def test_system_entities_and_device_registry(hass: HomeAssistant, device: FakeDevice) -> None:
    device.up_ms = 3_600_000
    entry = await setup_entry(hass)
    await until(hass, lambda: state(hass, "sensor", "sys-rssi").state == "-58")
    ent_reg = er.async_get(hass)
    rssi = ent_reg.async_get(eid(hass, "sensor", "sys-rssi"))
    assert rssi.entity_category == "diagnostic"
    assert rssi.disabled_by is None
    assert state(hass, "sensor", "sys-ip").state == "192.168.1.50"
    assert state(hass, "sensor", "sys-boot").attributes["device_class"] == "timestamp"
    for key in ("sys-heap", "sys-reset", "sys-clients"):
        reg = ent_reg.async_get(eid(hass, "sensor", key))
        assert reg.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert reg.entity_category == "diagnostic"
    restart = state(hass, "button", "sys-restart")
    assert restart.attributes["device_class"] == "restart"

    dev = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, DEVICE_ID), entry.entry_id)
    assert dev is not None
    assert dev.name == "Fake boiler"
    assert dev.manufacturer == "espFace"
    assert dev.sw_version == "1.0.0"
    assert dev.model == "ESP32-S3"
    assert dev.configuration_url == "http://192.168.1.50:80/"
    assert (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff") in dev.connections
    assert dev.config_entry_id == entry.entry_id

    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: restart.entity_id}, blocking=True)
    assert {"t": "sys", "cmd": "reboot"} in device.received


async def test_no_system_entities_without_caps(hass: HomeAssistant, device: FakeDevice) -> None:
    device.caps = []
    await setup_entry(hass)
    assert eid(hass, "sensor", "sys-rssi") is None
    assert eid(hass, "button", "sys-restart") is None
    assert not device.sent_of("sys")


async def test_upd_changes_state_and_bad_values_become_unknown(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    device.update(g1=30, l1="n/a", s1=True, sel=7, t1="x" * 300, t3="y" * 300, led2=0x000001, l2=12)
    await settle(hass)
    assert state(hass, "sensor", "g1").state == "30"
    assert state(hass, "sensor", "l1").state == STATE_UNKNOWN
    assert state(hass, "switch", "s1").state == STATE_ON
    assert state(hass, "select", "sel").state == STATE_UNKNOWN
    assert state(hass, "text", "t1").state == STATE_UNKNOWN
    assert state(hass, "sensor", "t3").state == STATE_UNKNOWN
    assert state(hass, "binary_sensor", "led2").attributes["rgb_color"] == [0, 0, 1]
    assert state(hass, "sensor", "l2").state == "12"
    device.update(t1="has digits 1", g1="hot", s1="yes")
    await settle(hass)
    assert state(hass, "text", "t1").state == STATE_UNKNOWN
    assert state(hass, "sensor", "g1").state == STATE_UNKNOWN
    assert state(hass, "switch", "s1").state == STATE_UNKNOWN


async def test_service_calls_send_messages_without_optimism(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    device.echo = False
    switch = state(hass, "switch", "s1").entity_id
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: switch}, blocking=True)
    await settle(hass)
    assert {"t": "set", "id": "s1", "v": True} in device.received
    assert hass.states.get(switch).state == STATE_OFF
    device.update(s1=True)
    await settle(hass)
    assert hass.states.get(switch).state == STATE_ON
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True)
    assert {"t": "set", "id": "s1", "v": False} in device.received

    device.echo = True
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: state(hass, "number", "sl").entity_id, "value": 65}, blocking=True
    )
    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: state(hass, "number", "sl").entity_id, "value": 65.5}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: state(hass, "select", "sel").entity_id, "option": "B"}, blocking=True
    )
    await hass.services.async_call(
        "text", "set_value", {ATTR_ENTITY_ID: state(hass, "text", "t1").entity_id, "value": "Kitchen"}, blocking=True
    )
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: state(hass, "button", "b1").entity_id}, blocking=True)
    with patch("custom_components.espface.button.HOLD_RELEASE_S", 0.01):
        await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: state(hass, "button", "b2").entity_id}, blocking=True)
    await settle(hass)
    sent = device.received
    assert {"t": "set", "id": "sl", "v": 65} in sent
    assert {"t": "set", "id": "sl", "v": 65.5} in sent
    assert {"t": "set", "id": "sel", "v": 2} in sent
    assert {"t": "set", "id": "t1", "v": "Kitchen"} in sent
    assert {"t": "ev", "id": "b1"} in sent
    holds = [m for m in sent if m.get("t") == "ev" and m.get("id") == "b2"]
    assert holds == [{"t": "ev", "id": "b2", "v": 1}, {"t": "ev", "id": "b2", "v": 0}]
    assert state(hass, "select", "sel").state == "B"
    assert state(hass, "number", "sl").state == "65.5"
    assert not device.sent_of("dlg")


async def test_command_while_disconnected_raises(hass: HomeAssistant, device: FakeDevice) -> None:
    from homeassistant.exceptions import HomeAssistantError

    await setup_entry(hass)
    switch = state(hass, "switch", "s1").entity_id
    device.refuse = True
    device.drop_all()
    await settle(hass)
    entity = hass.data["entity_components"]["switch"].get_entity(switch)
    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on()


async def test_prop_merges_live(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    device.push({"t": "prop", "id": "g1", "p": {"lbl": "Water"}})
    device.push({"t": "prop", "id": "d2", "p": {"unit": "rpm"}})
    device.push({"t": "prop", "id": "sl", "p": {"min": 10, "max": 50, "step": 2, "unit": "K"}})
    device.push({"t": "prop", "id": "sel", "p": {"opts": ["Low", "High"]}})
    device.push({"t": "prop", "id": "s1", "p": {"dis": True}})
    device.push({"t": "prop", "id": "l2", "p": {"dis": True}})
    device.push({"t": "prop", "id": "led1", "p": {"vis": False}})
    await settle(hass)
    g1 = state(hass, "sensor", "g1")
    assert g1.attributes["friendly_name"] == "Fake boiler Water"
    assert state(hass, "sensor", "d2").attributes["unit_of_measurement"] == "rpm"
    sl = state(hass, "number", "sl")
    assert (sl.attributes["min"], sl.attributes["max"], sl.attributes["step"]) == (10, 50, 2)
    assert sl.attributes["unit_of_measurement"] == "K"
    sel = state(hass, "select", "sel")
    assert sel.attributes["options"] == ["Low", "High"]
    assert sel.state == "High"
    assert state(hass, "switch", "s1").state == STATE_UNAVAILABLE
    assert state(hass, "sensor", "l2").state == "hello"
    assert state(hass, "binary_sensor", "led1").state == STATE_UNAVAILABLE
    device.push({"t": "prop", "id": "s1", "p": {"dis": False}})
    device.push({"t": "prop", "id": "led1", "p": {"vis": True}})
    device.push({"t": "prop", "id": "ghost", "p": {"lbl": "x"}})
    await settle(hass)
    assert state(hass, "switch", "s1").state == STATE_OFF
    assert state(hass, "binary_sensor", "led1").state == STATE_ON


async def test_prop_that_changes_the_entity_kind_rebuilds_it(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    device.push({"t": "prop", "id": "l2", "p": {"unit": "V"}})
    await settle(hass)
    l2 = state(hass, "sensor", "l2")
    assert l2.attributes["state_class"] == "measurement"
    assert l2.state == STATE_UNKNOWN


async def test_ui_rebuild_adds_removes_and_retypes(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    ent_reg = er.async_get(hass)
    old_l2 = state(hass, "sensor", "l2").entity_id
    old_s1 = state(hass, "switch", "s1").entity_id
    widgets = [w for w in WIDGETS if w["id"] not in ("l2", "s1")]
    widgets += [{"id": "s1", "ty": "slider", "lbl": "Pump"}, {"id": "new1", "ty": "gauge", "lbl": "Fresh"}]
    device.values.update(s1=12, new1=5)
    device.rebuild(widgets, rev=1)
    await settle(hass)
    assert hass.states.get(old_l2) is None
    assert ent_reg.async_get(old_l2) is None
    assert hass.states.get(old_s1) is None
    assert ent_reg.async_get(old_s1) is None
    assert state(hass, "number", "s1").state == "12"
    assert state(hass, "number", "s1").entity_id == "number.fake_boiler_pump"
    assert state(hass, "sensor", "new1").state == "5"
    assert state(hass, "sensor", "g1").state == "21.5"
    uids = {e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)}
    assert f"{DEVICE_ID}_l2" not in uids


async def test_stale_registry_entries_are_pruned_on_setup(hass: HomeAssistant, device: FakeDevice) -> None:
    from tests.ha.conftest import make_entry

    entry = make_entry()
    entry.add_to_hass(hass)
    ent_reg = er.async_get(hass)
    stale = ent_reg.async_get_or_create("sensor", DOMAIN, f"{DEVICE_ID}_gone", config_entry=entry)
    kept = ent_reg.async_get_or_create("sensor", DOMAIN, f"{DEVICE_ID}_g1", config_entry=entry)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert ent_reg.async_get(stale.entity_id) is None
    assert ent_reg.async_get(kept.entity_id) is not None
    assert hass.states.get(kept.entity_id).state == "21.5"


async def test_disabled_entity_survives_and_is_pruned_when_widget_goes(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    ent_reg = er.async_get(hass)
    heap = eid(hass, "sensor", "sys-heap")
    assert ent_reg.async_get(heap).disabled_by is not None
    device.update(g1=1)
    device.rebuild(WIDGETS)
    await settle(hass)
    assert ent_reg.async_get(heap) is not None
    device.caps = ["reboot"]
    device.drop_all()
    await until(hass, lambda: ent_reg.async_get(heap) is None)
    assert entry.state is ConfigEntryState.LOADED


async def test_unavailable_while_disconnected(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    g1 = state(hass, "sensor", "g1").entity_id
    device.refuse = True
    device.drop_all()
    await settle(hass)
    assert hass.states.get(g1).state == STATE_UNAVAILABLE
    assert state(hass, "switch", "s1").state == STATE_UNAVAILABLE
    device.refuse = False
    device.values["g1"] = 50
    await until(hass, lambda: hass.states.get(g1).state == "50")


async def test_unload_stops_the_session(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert all(c.closed for c in device.connections)
