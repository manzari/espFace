"""The `ha` widget hint: device class, state class, category and hide, from `ui` and from `prop`."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from tests.fakes import FakeDevice
from tests.ha.conftest import eid, settle, setup_entry, state

WIDGETS: list[dict[str, Any]] = [
    {"id": "hum", "ty": "gauge", "lbl": "Humidity", "unit": "%", "ha": {"dc": "humidity"}},
    {"id": "bat", "ty": "gauge", "lbl": "Battery", "unit": "%", "ha": {"dc": "battery", "cat": "diag"}},
    {"id": "pw", "ty": "display", "lbl": "Boiler", "unit": "°C", "ha": {"dc": "power"}},
    {"id": "nounit", "ty": "gauge", "lbl": "Bare", "ha": {"dc": "temperature"}},
    {"id": "en", "ty": "display", "lbl": "Meter", "unit": "kWh", "ha": {"sc": "total_increasing"}},
    {"id": "en2", "ty": "display", "lbl": "Meter 2", "unit": "kWh", "ha": {"sc": "measurement"}},
    {"id": "txt", "ty": "label", "lbl": "Status", "ha": {"sc": "measurement", "dc": "enum"}},
    {"id": "cfg", "ty": "gauge", "lbl": "Level", "ha": {"cat": "config"}},
    {"id": "door", "ty": "led", "lbl": "Door", "ha": {"dc": "door"}},
    {"id": "led", "ty": "led", "lbl": "Lamp", "ha": {"dc": "humidity"}},
    {"id": "sw", "ty": "switch", "lbl": "Socket", "ha": {"dc": "outlet", "cat": "config"}},
    {"id": "sl", "ty": "slider", "lbl": "Target", "unit": "°C", "ha": {"dc": "temperature"}},
    {"id": "sl2", "ty": "slider", "lbl": "Set", "unit": "°C", "ha": {"dc": "humidity"}},
    {"id": "hid", "ty": "switch", "lbl": "Secret", "ha": {"hide": True}},
    {"id": "fl", "ty": "flags", "lbl": "Bits", "opts": ["a", "b"], "ha": {"hide": True}},
    {"id": "odd", "ty": "gauge", "lbl": "Odd", "ha": {"dc": "Not Valid!", "sc": "sometimes", "cat": "x", "hide": 1, "x": 1}},
]
VALUES = {"hum": 40, "bat": 80, "pw": 60, "nounit": 1, "en": 10, "en2": 10, "txt": "ok", "cfg": 3, "door": True, "led": True, "sw": True}


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice(widgets=WIDGETS, values=VALUES, caps=[])


def attrs(hass: HomeAssistant, domain: str, key: str) -> dict[str, Any]:
    return dict(state(hass, domain, key).attributes)


def registry(hass: HomeAssistant, domain: str, key: str) -> er.RegistryEntry:
    entry = er.async_get(hass).async_get(eid(hass, domain, key))
    assert entry is not None
    return entry


async def test_hint_from_ui(hass: HomeAssistant, device: FakeDevice, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.espface")
    await setup_entry(hass)
    assert attrs(hass, "sensor", "hum")["device_class"] == "humidity"
    assert attrs(hass, "sensor", "hum")["state_class"] == "measurement"
    assert attrs(hass, "sensor", "bat")["device_class"] == "battery"
    assert registry(hass, "sensor", "bat").entity_category == "diagnostic"
    assert attrs(hass, "sensor", "pw")["device_class"] == "temperature"
    assert "device_class" not in attrs(hass, "sensor", "nounit")
    assert attrs(hass, "sensor", "en")["state_class"] == "total_increasing"
    assert attrs(hass, "sensor", "en2")["state_class"] == "total"
    txt = attrs(hass, "sensor", "txt")
    assert "state_class" not in txt
    assert "device_class" not in txt
    assert registry(hass, "sensor", "cfg").entity_category is None
    assert attrs(hass, "binary_sensor", "door")["device_class"] == "door"
    assert "device_class" not in attrs(hass, "binary_sensor", "led")
    assert attrs(hass, "switch", "sw")["device_class"] == "outlet"
    assert registry(hass, "switch", "sw").entity_category == "config"
    assert attrs(hass, "number", "sl")["device_class"] == "temperature"
    assert "device_class" not in attrs(hass, "number", "sl2")
    assert eid(hass, "switch", "hid") is None
    assert eid(hass, "switch", "fl-0") is None
    odd = registry(hass, "sensor", "odd")
    assert (odd.entity_category, odd.original_device_class) == (None, None)
    assert attrs(hass, "sensor", "odd")["state_class"] == "measurement"

    assert "ha.dc 'power' does not fit" in caplog.text
    assert "ha.cat config is not allowed" in caplog.text
    complaints = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name.startswith("homeassistant.components")]
    assert not complaints, [r.getMessage() for r in complaints]


async def test_hint_from_prop(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    ent_reg = er.async_get(hass)
    hum = eid(hass, "sensor", "hum")
    ent_reg.async_update_entity(hum, name="Bathroom")

    device.push({"t": "prop", "id": "hum", "p": {"ha": {"dc": "moisture", "cat": "diag"}}})
    await settle(hass)
    assert eid(hass, "sensor", "hum") == hum
    reg = ent_reg.async_get(hum)
    assert (reg.name, reg.entity_category) == ("Bathroom", "diagnostic")
    st = hass.states.get(hum)
    assert (st.attributes["device_class"], st.state) == ("moisture", "40")

    device.push({"t": "prop", "id": "hum", "p": {"lbl": "Air"}})
    await settle(hass)
    assert ent_reg.async_get(hum).entity_category == "diagnostic"

    device.push({"t": "prop", "id": "sw", "p": {"ha": {"hide": True}}})
    await settle(hass)
    assert eid(hass, "switch", "sw") is None
    device.push({"t": "prop", "id": "sw", "p": {"ha": {}}})
    await settle(hass)
    sw = state(hass, "switch", "sw")
    assert sw.state == STATE_ON
    assert "device_class" not in sw.attributes
    assert registry(hass, "switch", "sw").entity_category is None

    device.push({"t": "prop", "id": "hid", "p": {"ha": {"dc": "outlet"}}})
    await settle(hass)
    assert attrs(hass, "switch", "hid")["device_class"] == "outlet"

    device.push({"t": "prop", "id": "sl", "p": {"unit": "%"}})
    await settle(hass)
    assert "device_class" not in attrs(hass, "number", "sl")
