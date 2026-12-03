"""Toast, log, console and dialog events, the replay rule, the rate limit and the espface.answer_dialog action."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.espface.const import DOMAIN
from custom_components.espface.diagnostics import async_get_config_entry_diagnostics
from tests.fakes import DEFAULT_VALUES, DEFAULT_WIDGETS, FakeDevice
from tests.ha.conftest import DEVICE_ID, eid, settle, setup_entry, state, until

WIDGETS = [*DEFAULT_WIDGETS, {"id": "lg", "ty": "log", "lbl": "Events"}, {"id": "lg2", "ty": "log", "ha": {"hide": True}}]
TOAST = "event.fake_boiler_notification"
DIALOG = "event.fake_boiler_dialog"
LOG = "event.fake_boiler_events"


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice(widgets=WIDGETS, values=DEFAULT_VALUES, caps=[])


def fired(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]]:
    """Every event the entity fires from now on (a new event timestamp), as event_type plus attributes."""
    out: list[dict[str, Any]] = []
    current = hass.states.get(entity_id)
    last = [current.state if current else None]

    @callback
    def changed(event: Event) -> None:
        new: State | None = event.data["new_state"]
        if event.data["entity_id"] != entity_id or new is None or new.state in ("unknown", "unavailable", last[0]):
            return
        last[0] = new.state
        out.append({k: v for k, v in new.attributes.items() if k not in ("event_types", "friendly_name")})

    hass.bus.async_listen("state_changed", changed)
    return out


def ha_device_id(hass: HomeAssistant) -> str:
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    dev = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, DEVICE_ID), entry.entry_id)
    assert dev is not None
    return dev.id


async def answer(hass: HomeAssistant, **data: Any) -> None:
    await hass.services.async_call(DOMAIN, "answer_dialog", {"device_id": ha_device_id(hass), **data}, blocking=True)
    await settle(hass)


async def test_toast_event(hass: HomeAssistant, device: FakeDevice) -> None:
    await setup_entry(hass)
    st = hass.states.get(TOAST)
    assert st.state == STATE_UNKNOWN
    assert st.attributes["event_types"] == ["info", "warn", "err"]
    events = fired(hass, TOAST)
    device.push({"t": "toast", "msg": "Filter due", "lvl": "warn"})
    device.push({"t": "toast", "msg": 42})
    device.push({"t": "toast", "lvl": "err"})
    await settle(hass)
    assert events == [{"event_type": "warn", "message": "Filter due"}, {"event_type": "info", "message": "42"}]


async def test_log_lines_fire_but_history_never_does(hass: HomeAssistant, device: FakeDevice) -> None:
    device.log("booted", log_id="lg")
    device.log("old", log_id="lg", ts=1200)
    device.open_dialog("d1", "confirm", "Drain the tank?", title="Service")
    await setup_entry(hass)
    assert hass.states.get(LOG).state == STATE_UNKNOWN
    assert eid(hass, "event", "lg2") is None
    dialog = hass.states.get(DIALOG)
    assert dialog.attributes["event_type"] == "confirm"
    assert dialog.attributes["dialog_id"] == "d1"

    lines = fired(hass, LOG)
    dialogs = fired(hass, DIALOG)
    device.up_ms = 9000
    device.log("live", log_id="lg", color="#0f0")
    device.log("hidden", log_id="lg2")
    device.log("console")
    await settle(hass)
    assert lines == [{"event_type": "line", "message": "live", "color": "#0f0"}]

    device.up_ms = 15000
    device.drop_all()
    await until(hass, lambda: device.authed and hass.states.get(LOG).state != "unavailable")
    await settle(hass)
    await asyncio.sleep(0.1)
    await settle(hass)
    assert len(lines) == 1
    assert dialogs == []

    device.log("after reconnect", log_id="lg")
    await settle(hass)
    assert [e["message"] for e in lines] == ["live", "after reconnect"]


async def test_dialog_closed_while_away_fires_closed(hass: HomeAssistant, device: FakeDevice) -> None:
    device.open_dialog("d1", "prompt", "Name?", default="Tank", timeout=30)
    await setup_entry(hass)
    dialogs = fired(hass, DIALOG)
    device.refuse = True
    device.drop_all()
    await settle(hass)
    device.close_dialog("d1", notify=False)
    device.open_dialog("d2", "confirm", "Sure?")
    device.refuse = False
    await until(hass, lambda: len(dialogs) >= 2)
    await settle(hass)
    assert dialogs == [
        {"event_type": "confirm", "dialog_id": "d2", "title": None, "message": "Sure?", "default": None, "timeout": 60},
        {"event_type": "closed", "dialog_id": "d1", "title": None, "message": "Name?", "default": "Tank", "timeout": 30},
    ]


async def test_answer_dialog_action(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    dialogs = fired(hass, DIALOG)
    with pytest.raises(ServiceValidationError) as err:
        await answer(hass, ok=True)
    assert err.value.translation_key == "no_dialog"

    device.open_dialog("d1", "confirm", "Drain?")
    device.open_dialog("d2", "prompt", "Name?", default="Tank")
    await settle(hass)
    assert [d["dialog_id"] for d in dialogs] == ["d1", "d2"]
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert [d["dialog_id"] for d in diag["device"]["dialogs"]] == ["d1", "d2"]

    await answer(hass, ok=True)
    assert device.answers[-1] == {"t": "dlg", "id": "d2", "ok": True, "v": "Tank"}
    assert dialogs[-1]["event_type"] == "closed"
    assert dialogs[-1]["dialog_id"] == "d2"
    with pytest.raises(ServiceValidationError) as err:
        await answer(hass, ok=True, dialog_id="d2")
    assert err.value.translation_key == "unknown_dialog"
    await answer(hass, ok=False, dialog_id="d1", value="ignored")
    assert device.answers[-1] == {"t": "dlg", "id": "d1", "ok": False}

    device.open_dialog("d3", "prompt", "Code?")
    await settle(hass)
    await answer(hass, ok=True, value="1234")
    assert device.answers[-1] == {"t": "dlg", "id": "d3", "ok": True, "v": "1234"}
    assert len(device.sent_of("dlg")) == 3

    device.open_dialog("d4", "confirm", "Again?")
    await settle(hass)
    device.refuse = True
    device.drop_all()
    await settle(hass)
    with pytest.raises(ServiceValidationError) as err:
        await answer(hass, ok=True)
    assert err.value.translation_key == "device_offline"

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "answer_dialog", {"device_id": "nope", "ok": True}, blocking=True)
    assert err.value.translation_key == "invalid_device"
    await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    with pytest.raises(ServiceValidationError) as err:
        await answer(hass, ok=True)
    assert err.value.translation_key == "device_offline"


async def test_events_are_rate_limited(hass: HomeAssistant, device: FakeDevice) -> None:
    with patch("custom_components.espface.event.EVENT_BURST", 3), patch("custom_components.espface.event.EVENT_RATE", 20.0):
        await setup_entry(hass)
        toasts = fired(hass, TOAST)
        lines = fired(hass, LOG)
        for i in range(6):
            device.push({"t": "toast", "msg": f"t{i}"})
            device.log(f"l{i}", log_id="lg", ts=6000 + i)
        await settle(hass)
        assert [e["message"] for e in toasts] == ["t0", "t1", "t2"]
        assert [e["message"] for e in lines] == ["l0", "l1", "l2"]
        await asyncio.sleep(0.1)
        device.push({"t": "toast", "msg": "late"})
        await settle(hass)
        assert toasts[-1] == {"event_type": "info", "message": "late", "dropped": 3}
        device.push({"t": "toast", "msg": "next"})
        await settle(hass)
        assert "dropped" not in toasts[-1]


async def test_console_event_is_disabled_by_default(hass: HomeAssistant, device: FakeDevice) -> None:
    entry = await setup_entry(hass)
    ent_reg = er.async_get(hass)
    console = eid(hass, "event", "sys-console")
    reg = ent_reg.async_get(console)
    assert reg.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert reg.entity_category == "diagnostic"
    assert hass.states.get(console) is None

    ent_reg.async_update_entity(console, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    lines = fired(hass, console)
    device.log("hello", color="red")
    await settle(hass)
    assert lines == [{"event_type": "line", "message": "hello", "color": "red"}]
    assert state(hass, "event", "sys-console").attributes["event_type"] == "line"
