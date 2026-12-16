"""Setup outcomes, runtime reauth, the old-firmware repair issue and diagnostics."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.espface.const import DOMAIN
from custom_components.espface.diagnostics import async_get_config_entry_diagnostics
from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, make_entry, settle, setup_entry, until

ISSUE = f"old_firmware_{DEVICE_ID}"


def reauth_flows(hass: HomeAssistant) -> list[dict[str, Any]]:
    return [f for f in hass.config_entries.flow.async_progress() if f["context"]["source"] == SOURCE_REAUTH]


async def test_setup_retries_when_unreachable(hass: HomeAssistant, device: FakeDevice) -> None:
    device.refuse = True
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_waits_out_a_busy_device(hass: HomeAssistant, device: FakeDevice) -> None:
    device.max_clients = 0
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert any(m for c in device.connections for m in [c] if c.closed)


async def test_setup_with_rejected_token_starts_reauth(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = await setup_entry(hass, token="dead" * 8)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reauth_flows(hass)) == 1


async def test_setup_with_token(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = await setup_entry(hass, token="ab" * 16)
    assert entry.state is ConfigEntryState.LOADED
    assert device.sent_of("hello")[0]["tok"] == "ab" * 16
    assert not device.sent_of("auth")


async def test_runtime_token_rejection_starts_reauth_once(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = await setup_entry(hass, token="ab" * 16)
    device.tokens.clear()
    device.drop_all()
    await until(hass, lambda: len(reauth_flows(hass)) == 1)
    await settle(hass)
    assert entry.runtime_data.client.state.value == "auth_failed"
    assert entry.runtime_data.client.state == "auth_failed"
    assert hass.states.get("sensor.fake_boiler_temperature").state == "unavailable"


async def test_time_message_uses_ha_time_zone(hass: HomeAssistant, device: FakeDevice) -> None:
    await hass.config.async_set_time_zone("Asia/Kolkata")
    await setup_entry(hass)
    time_msgs = device.sent_of("time")
    assert time_msgs[0]["tz"] == 330
    assert device.received[1:3] == [time_msgs[0], {"t": "page", "all": True}]
    await hass.config.async_set_time_zone("UTC")


async def test_old_firmware_repair_issue(hass: HomeAssistant, device: FakeDevice) -> None:
    device.page_all = False
    entry = await setup_entry(hass)
    issues = ir.async_get(hass)
    await until(hass, lambda: issues.async_get_issue(DOMAIN, ISSUE) is not None)
    issue = issues.async_get_issue(DOMAIN, ISSUE)
    assert issue.translation_key == "old_firmware"
    assert issue.translation_placeholders == {"name": "Fake boiler"}
    assert issue.severity is ir.IssueSeverity.WARNING
    assert hass.states.get("text.fake_boiler_name").state == "unknown"
    assert entry.state is ConfigEntryState.LOADED

    device.page_all = True
    device.drop_all()
    await until(hass, lambda: issues.async_get_issue(DOMAIN, ISSUE) is None)
    await until(hass, lambda: hass.states.get("text.fake_boiler_name").state == "Boiler")


async def test_no_issue_for_single_page_legacy_device(hass: HomeAssistant, device: FakeDevice) -> None:
    device.page_all = False
    device.widgets = [w for w in device.widgets if w["ty"] != "page" and w["id"] != "name"]
    entry = await setup_entry(hass)
    await until(hass, lambda: entry.runtime_data.client.page_all is False)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None


async def test_issue_removed_with_entry(hass: HomeAssistant, device: FakeDevice) -> None:
    device.page_all = False
    entry = await setup_entry(hass)
    await until(hass, lambda: ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is not None)
    await hass.config_entries.async_remove(entry.entry_id)
    await settle(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None


async def test_diagnostics_redact_token_and_secrets(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    device.widgets.append({"id": "pw", "ty": "text", "lbl": "Password", "secret": True})
    device.values["pw"] = "hunter2"
    entry = await setup_entry(hass, token="ab" * 16)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = repr(diag)
    assert "ab" * 16 not in text
    assert "hunter2" not in text
    assert diag["entry"]["data"]["token"] == "**REDACTED**"
    assert diag["device"]["values"]["pw"] == "**REDACTED**"
    assert diag["device"]["values"]["temp"] == 42.5
    assert diag["device"]["hello"]["id"] == DEVICE_ID
    assert diag["device"]["entities"]["temp"] == ["sensor", "numeric"]
    assert "pw" not in diag["device"]["entities"]


async def test_flag_is_stored_when_the_device_turns_out_to_encrypt(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["encrypted"] is True
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["device"]["encrypted"] is True
    assert diag["entry"]["data"]["encrypted"] is True


async def test_encrypted_entry_resumes_with_psk(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_entry(token="ab" * 16, encrypted=True)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert device.sent_of("hello")[0]["kx"]["m"] == "psk"
    assert not any(h.get("tok") for h in device.sent_of("hello"))


async def test_downgrade_at_setup_starts_reauth_and_sends_nothing(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_entry(token="ab" * 16, encrypted=True)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reauth_flows(hass)) == 1
    assert {m["t"] for m in device.received} == {"hello"}
    assert not any(h.get("tok") for h in device.sent_of("hello"))
    assert entry.data["encrypted"] is True


async def test_downgrade_at_runtime_stops_the_session_and_starts_reauth(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_entry(token="ab" * 16, encrypted=True)
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    device.enc = False
    n = len(device.received)
    device.drop_all()
    await until(hass, lambda: len(reauth_flows(hass)) == 1)
    await settle(hass)
    assert {m["t"] for m in device.received[n:]} == {"hello"}
    assert not any("tok" in m for m in device.received[n:])
    assert hass.states.get("text.fake_boiler_name").state == "unavailable"
    assert entry.data["encrypted"] is True
    assert entry.runtime_data.client.state.value == "auth_failed"
