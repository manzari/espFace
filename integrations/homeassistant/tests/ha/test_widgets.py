"""Entities of flags, color, datetime, chart, image and stream widgets, and widgets that get none."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.components.camera import async_get_image
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, eid, entity, settle, setup_entry, state, until

CAM = "http://192.168.1.60:81/stream"
WIDGETS: list[dict[str, Any]] = [
    {"id": "main", "ty": "page", "lbl": "Main"},
    {"id": "fl", "ty": "flags", "lbl": "Days", "opts": ["Mon", "", "Wed"]},
    {"id": "fr", "ty": "flags", "lbl": "Alarms", "opts": ["Low", "High"], "ro": True},
    {"id": "col", "ty": "color", "lbl": "Strip"},
    {"id": "col2", "ty": "color", "lbl": "Lamp"},
    {"id": "colr", "ty": "color", "lbl": "Tint", "ro": True},
    {"id": "dt", "ty": "datetime", "lbl": "Start"},
    {"id": "dd", "ty": "datetime", "lbl": "Day", "mode": "date"},
    {"id": "tt", "ty": "datetime", "lbl": "Alarm", "mode": "time"},
    {"id": "dtr", "ty": "datetime", "lbl": "Built", "ro": True},
    {"id": "ddr", "ty": "datetime", "lbl": "Due", "mode": "date", "ro": True},
    {"id": "ttr", "ty": "datetime", "lbl": "Sunrise", "mode": "time", "ro": True},
    {"id": "ch", "ty": "chart", "lbl": "Climate", "unit": "°C", "series": [{"id": "in", "lbl": "Inside"}, {"id": "out"}]},
    {"id": "img", "ty": "image", "lbl": "Plan", "src": "/plan.png"},
    {"id": "img2", "ty": "image", "lbl": "Dot", "src": "data:image/png;base64,aGk="},
    {"id": "img3", "ty": "image", "lbl": "Nothing"},
    {"id": "img4", "ty": "image", "lbl": "Script", "src": "javascript:alert(1)"},
    {"id": "cam", "ty": "stream", "lbl": "Door cam", "src": CAM},
    {"id": "cam2", "ty": "stream", "lbl": "Local cam", "src": "/stream"},
    {"id": "cam3", "ty": "stream", "lbl": "No cam"},
    {"id": "tb", "ty": "table", "lbl": "Table", "cols": [{"lbl": "a"}]},
    {"id": "mp", "ty": "map", "lbl": "Map"},
    {"id": "clk", "ty": "clock", "lbl": "Clock"},
    {"id": "joy", "ty": "joystick", "lbl": "Joy"},
    {"id": "dp", "ty": "dpad", "lbl": "Pad"},
    {"id": "tx", "ty": "textblock", "text": "hi"},
    {"id": "grp", "ty": "group", "lbl": "Group"},
    {"id": "hdr", "ty": "header", "lbl": "Header"},
]
DAY_2024_03_10 = 1710025200  # Europe/Berlin midnight
VALUES: dict[str, Any] = {
    "fl": 0b101,
    "fr": 0b10,
    "col": 0xFF0000,
    "col2": 0,
    "colr": 0x00FF80,
    "dt": 1_700_000_000,
    "dd": DAY_2024_03_10,
    "tt": 7 * 3600 + 30 * 60,
    "dtr": 1_700_000_000,
    "ddr": DAY_2024_03_10,
    "ttr": 7 * 3600 + 30 * 60,
    "joy": [0, 0],
}


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice(widgets=WIDGETS, values=VALUES, caps=[])


@pytest.fixture(autouse=True)
async def berlin(hass: HomeAssistant) -> AsyncGenerator[None]:
    old = hass.config.time_zone
    await hass.config.async_set_time_zone("Europe/Berlin")
    yield
    await hass.config.async_set_time_zone(old)


def sets(device: FakeDevice, wid: str) -> list[Any]:
    return [m["v"] for m in device.sent_of("set") if m["id"] == wid]


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data: Any) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)
    await settle(hass)


async def test_widgets_without_entities(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    uids = {e.unique_id.removeprefix(f"{DEVICE_ID}_") for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    for wid in ("tb", "mp", "clk", "joy", "dp", "tx", "grp", "hdr", "main", "fl", "fr", "ch"):
        assert wid not in uids
    assert {"fl-0", "fl-2", "fr-0", "fr-1", "ch-in", "ch-out"} <= uids
    assert "fl-1" not in uids


async def test_flags(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    mon = state(hass, "switch", "fl-0")
    assert mon.entity_id == "switch.fake_boiler_days_mon"
    assert mon.state == STATE_ON
    assert state(hass, "switch", "fl-2").state == STATE_ON
    assert state(hass, "binary_sensor", "fr-0").state == STATE_OFF
    high = state(hass, "binary_sensor", "fr-1")
    assert (high.state, high.name) == (STATE_ON, "Fake boiler Alarms High")
    assert eid(hass, "switch", "fr-0") is None

    await call(hass, "switch", "turn_off", mon.entity_id)
    assert sets(device, "fl") == [0b100]
    assert state(hass, "switch", "fl-0").state == STATE_OFF
    assert state(hass, "switch", "fl-2").state == STATE_ON

    device.echo = False
    await call(hass, "switch", "turn_on", mon.entity_id)
    assert sets(device, "fl")[-1] == 0b101
    assert state(hass, "switch", "fl-0").state == STATE_OFF

    device.update(fl="x")
    await settle(hass)
    assert state(hass, "switch", "fl-0").state == STATE_UNKNOWN
    await call(hass, "switch", "turn_on", state(hass, "switch", "fl-2").entity_id)
    assert sets(device, "fl")[-1] == 0b100

    device.push({"t": "prop", "id": "fl", "p": {"opts": ["Sun", "Tue"]}})
    await settle(hass)
    assert state(hass, "switch", "fl-0").name == "Fake boiler Days Sun"
    assert eid(hass, "switch", "fl-1") is not None
    assert eid(hass, "switch", "fl-2") is None


async def test_color_light(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    light = state(hass, "light", "col")
    assert light.state == STATE_ON
    assert light.attributes["color_mode"] == "rgb"
    assert light.attributes["brightness"] == 255
    assert light.attributes["rgb_color"] == (255, 0, 0)

    device.update(col=0x402010)
    await settle(hass)
    light = state(hass, "light", "col")
    assert light.attributes["brightness"] == 64
    assert light.attributes["rgb_color"] == (255, 128, 64)

    await call(hass, "light", "turn_off", light.entity_id)
    assert sets(device, "col") == [0]
    assert state(hass, "light", "col").state == STATE_OFF
    await call(hass, "light", "turn_on", light.entity_id)
    assert sets(device, "col")[-1] == 0x402010
    await call(hass, "light", "turn_on", light.entity_id, rgb_color=[0, 0, 255], brightness=128)
    assert sets(device, "col")[-1] == 0x000080
    await call(hass, "light", "turn_on", light.entity_id, brightness=255)
    assert sets(device, "col")[-1] == 0x0000FF
    await call(hass, "light", "turn_on", light.entity_id, rgb_color=[0, 0, 0])
    assert sets(device, "col")[-1] == 0

    lamp = state(hass, "light", "col2")
    assert lamp.state == STATE_OFF
    await call(hass, "light", "turn_on", lamp.entity_id)
    assert sets(device, "col2") == [0xFFFFFF]

    assert eid(hass, "light", "colr") is None
    assert state(hass, "sensor", "colr").state == "#00ff80"


async def test_datetime_entities(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    dt = state(hass, "datetime", "dt")
    assert dt.state == "2023-11-14T22:13:20+00:00"
    assert state(hass, "date", "dd").state == "2024-03-10"
    assert state(hass, "time", "tt").state == "07:30:00"

    await call(hass, "datetime", "set_value", dt.entity_id, datetime="2024-01-01 12:00:00")
    assert sets(device, "dt") == [1704106800]
    assert state(hass, "datetime", "dt").state == "2024-01-01T11:00:00+00:00"
    await call(hass, "date", "set_value", state(hass, "date", "dd").entity_id, date="2024-07-01")
    assert sets(device, "dd") == [1719784800]
    assert state(hass, "date", "dd").state == "2024-07-01"
    await call(hass, "time", "set_value", state(hass, "time", "tt").entity_id, time="21:15:05")
    assert sets(device, "tt") == [76505]
    assert state(hass, "time", "tt").state == "21:15:05"

    dtr = state(hass, "sensor", "dtr")
    assert (dtr.state, dtr.attributes["device_class"]) == ("2023-11-14T22:13:20+00:00", "timestamp")
    ddr = state(hass, "sensor", "ddr")
    assert (ddr.state, ddr.attributes["device_class"]) == ("2024-03-10", "date")
    assert state(hass, "sensor", "ttr").state == "07:30:00"

    device.push({"t": "prop", "id": "dt", "p": {"dis": True}})
    device.update(dtr="soon")
    await settle(hass)
    assert state(hass, "datetime", "dt").state == STATE_UNAVAILABLE
    assert state(hass, "sensor", "dtr").state == STATE_UNKNOWN


async def test_chart_series_sensors_are_throttled(hass: HomeAssistant, device: FakeDevice) -> None:
    with patch("custom_components.espface.sensor.CHART_MIN_INTERVAL_S", 0.5):
        await setup_entry(hass)
        inside = state(hass, "sensor", "ch-in")
        assert inside.name == "Fake boiler Climate Inside"
        assert state(hass, "sensor", "ch-out").name == "Fake boiler Climate out"
        assert inside.state == STATE_UNKNOWN
        assert inside.attributes["unit_of_measurement"] == "°C"
        assert inside.attributes["device_class"] == "temperature"
        assert inside.attributes["state_class"] == "measurement"

        device.push({"t": "pts", "id": "ch", "s": "in", "p": [[5000, 21.5]]})
        await until(hass, lambda: state(hass, "sensor", "ch-in").state == "21.5")

        writes: list[str] = []

        @callback
        def changed(event: Event) -> None:
            if event.data["entity_id"] == inside.entity_id:
                writes.append(event.data["new_state"].state)

        hass.bus.async_listen("state_changed", changed)
        for i, v in enumerate((22, 23, 24)):
            device.push({"t": "pts", "id": "ch", "s": "in", "p": [[5001 + i, v]]})
        await settle(hass)
        assert state(hass, "sensor", "ch-in").state == "21.5"
        await until(hass, lambda: writes == ["24"])
        assert state(hass, "sensor", "ch-out").state == STATE_UNKNOWN

        device.push({"t": "prop", "id": "ch", "p": {"unit": "K", "series": [{"id": "in", "lbl": "Room"}]}})
        await settle(hass)
        room = state(hass, "sensor", "ch-in")
        assert (room.name, room.state, room.attributes["unit_of_measurement"]) == ("Fake boiler Climate Room", "24", "K")
        assert eid(hass, "sensor", "ch-out") is None


async def test_image(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    img = entity(hass, "image", "img")
    assert img.image_url == "http://192.168.1.50:80/plan.png"
    before = state(hass, "image", "img").state
    assert before not in (STATE_UNKNOWN, STATE_UNAVAILABLE)

    device.push({"t": "prop", "id": "img", "p": {"lbl": "Floor"}})
    await settle(hass)
    assert state(hass, "image", "img").state == before
    device.push({"t": "prop", "id": "img", "p": {"src": "https://example.com/b.png"}})
    await settle(hass)
    assert img.image_url == "https://example.com/b.png"
    assert state(hass, "image", "img").state > before

    dot = entity(hass, "image", "img2")
    assert dot.image_url is None
    assert dot.content_type == "image/png"
    assert await dot.async_image() == b"hi"
    assert state(hass, "image", "img3").state == STATE_UNAVAILABLE
    assert state(hass, "image", "img4").state == STATE_UNAVAILABLE


async def test_stream_camera(hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    await setup_entry(hass)
    cam = state(hass, "camera", "cam")
    assert cam.state == "idle"
    assert entity(hass, "camera", "cam").stream_url == CAM
    assert entity(hass, "camera", "cam2").stream_url == "http://192.168.1.50:80/stream"
    assert state(hass, "camera", "cam3").state == STATE_UNAVAILABLE

    aioclient_mock.get(CAM, content=b"--frame\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8jpeg\xff\xd9\r\n--frame")
    image = await async_get_image(hass, cam.entity_id)
    assert image.content == b"\xff\xd8jpeg\xff\xd9"

    aioclient_mock.clear_requests()
    aioclient_mock.get(CAM, exc=aiohttp.ClientError())
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, cam.entity_id)

    device.push({"t": "prop", "id": "cam", "p": {"src": ""}})
    await settle(hass)
    assert state(hass, "camera", "cam").state == STATE_UNAVAILABLE
