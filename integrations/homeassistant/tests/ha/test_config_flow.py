"""Every config flow path: manual, zeroconf, PIN, lockout, reauth, reconfigure."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from ipaddress import ip_address
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.espface.const import DOMAIN
from tests.fakes import FakeDevice
from tests.ha.conftest import DEVICE_ID, HOST, make_entry

USER_INPUT = {"host": HOST, "port": 80}


@pytest.fixture(autouse=True)
async def no_setup(hass: HomeAssistant) -> AsyncGenerator[AsyncMock]:
    with (
        patch("custom_components.espface.async_setup_entry", return_value=True) as mock,
        patch("custom_components.espface.async_unload_entry", return_value=True),
    ):
        yield mock
        for entry in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)


def zeroconf_info(props: dict[str, str], host: str = "192.168.1.77", port: int = 8080) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        port=port,
        hostname="boiler.local.",
        type="_espface._tcp.local.",
        name="Fake boiler._espface._tcp.local.",
        properties=props,
    )


async def start_user(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def test_user_without_pin(hass: HomeAssistant, device: FakeDevice, no_setup: AsyncMock) -> None:
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Fake boiler"
    assert result["data"] == {"host": HOST, "port": 80, "id": DEVICE_ID, "name": "Fake boiler", "token": None, "encrypted": False}
    assert result["result"].unique_id == DEVICE_ID
    assert {k: v for k, v in device.received[0].items() if k != "kx"} == {"t": "hello", "v": 1, "client": "hub"}
    assert all(c.closed for c in device.connections)
    assert no_setup.call_count == 1


async def test_user_cannot_connect_then_recovers(hass: HomeAssistant, device: FakeDevice) -> None:
    device.refuse = True
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    device.refuse = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_silent_device_times_out(hass: HomeAssistant, device: FakeDevice) -> None:
    device.silent = True
    result = await start_user(hass)
    with patch("custom_components.espface.config_flow.FLOW_TIMEOUT", 0.05):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_busy(hass: HomeAssistant, device: FakeDevice) -> None:
    device.max_clients = 0
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "busy"}


async def test_user_unsupported_version(hass: HomeAssistant, device: FakeDevice) -> None:
    device.version = 2
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["errors"] == {"base": "unsupported_version"}


async def test_user_with_pin_wrong_then_right(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pin"
    assert result["errors"] == {}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "0000"})
    assert result["step_id"] == "pin"
    assert result["errors"] == {"base": "invalid_pin"}
    assert result["description_placeholders"]["left"] == "4"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    token = result["data"]["token"]
    assert token in device.tokens
    assert "pin" not in result["data"]


async def test_pin_lockout_shows_seconds(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.failed = 4
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "0000"})
    assert result["errors"] == {"base": "locked"}
    assert result["description_placeholders"]["lock"] == "60"


async def test_locked_device_opens_pin_step_with_lock(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.locked_for = 42
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "pin"
    assert result["errors"] == {"base": "locked"}
    assert result["description_placeholders"]["lock"] == "42"
    device.locked_for = 0
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_flaky_auth_is_retried(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.flaky_auth = True
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(device.sent_of("auth")) == 2


async def test_user_already_configured_updates_host(hass: HomeAssistant) -> None:
    entry = make_entry(host="10.0.0.9")
    entry.add_to_hass(hass)
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == HOST


async def test_zeroconf_confirm_and_create(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info({"id": DEVICE_ID, "name": "Fake boiler", "v": "1"})
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": "Fake boiler", "host": "192.168.1.77"}
    assert not device.connections
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["host"] == "192.168.1.77"
    assert result["data"]["port"] == 8080


async def test_zeroconf_with_pin(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info({"id": DEVICE_ID, "name": "Fake boiler", "v": "1"})
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["token"] in device.tokens


async def test_zeroconf_other_device_answers(hass: HomeAssistant, device: FakeDevice) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info({"id": "ffeedd", "name": "Other", "v": "1"})
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


@pytest.mark.parametrize(
    ("props", "reason"),
    [
        ({"id": DEVICE_ID, "v": "2"}, "unsupported_version"),
        ({"name": "x", "v": "1"}, "invalid_discovery"),
        ({"id": DEVICE_ID, "v": "x"}, "invalid_discovery"),
    ],
)
async def test_zeroconf_aborts(hass: HomeAssistant, props: dict[str, str], reason: str) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(props)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_zeroconf_known_device_updates_address(hass: HomeAssistant) -> None:
    entry = make_entry()
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info({"id": DEVICE_ID, "name": "Fake boiler", "v": "1"})
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == "192.168.1.77"
    assert entry.data["port"] == 8080


async def test_reauth(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1111"})
    assert result["errors"] == {"base": "invalid_pin"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["token"] in device.tokens


async def test_reauth_wrong_device(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.id = "ffeedd"
    entry = make_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


async def test_reconfigure(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_entry(token="ab" * 16)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "10.1.1.1", "port": 8080})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "10.1.1.1"
    assert entry.data["port"] == 8080
    assert entry.data["token"] == "ab" * 16


async def test_reconfigure_needs_pin(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_entry(token="dead" * 8)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "10.1.1.1", "port": 80})
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == "10.1.1.1"
    assert entry.data["token"] in device.tokens


async def test_reconfigure_other_device(hass: HomeAssistant, device: FakeDevice) -> None:
    device.id = "ffeedd"
    entry = make_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "10.1.1.1", "port": 80})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data["host"] == HOST


async def test_reconfigure_cannot_connect(hass: HomeAssistant, device: FakeDevice) -> None:
    device.refuse = True
    entry = make_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "10.1.1.1", "port": 80})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_with_encrypted_device_stores_the_flag(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    device.pin = "1234"
    result = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["step_id"] == "pin"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["encrypted"] is True
    assert result["data"]["token"] in device.tokens
    assert not any(h.get("tok") for h in device.sent_of("hello"))


async def test_reauth_of_an_encrypted_device_keeps_the_flag(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    device.pin = "1234"
    entry = make_entry(token="dead" * 8, encrypted=True)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["encrypted"] is True
    assert entry.data["token"] in device.tokens


async def test_reauth_downgrade_needs_an_explicit_step_and_clears_flag_and_token(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    device.tokens.add("ab" * 16)
    entry = make_entry(token="ab" * 16, encrypted=True)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_downgrade"
    assert [m["t"] for m in device.received] == ["hello"]
    assert not any(h.get("tok") for h in device.sent_of("hello"))
    assert entry.data["encrypted"] is True
    assert entry.data["token"] == "ab" * 16
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["reason"] == "reauth_successful"
    assert entry.data["encrypted"] is False
    assert entry.data["token"] in device.tokens
    assert entry.data["token"] != "ab" * 16


async def test_reauth_downgrade_pin_step_cannot_skip_the_warning(hass: HomeAssistant, device: FakeDevice) -> None:
    device.enc = True
    device.pin = "1234"
    entry = make_entry(token="dead" * 8, encrypted=True)
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    device.enc = False
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"pin": "1234"})
    assert result["step_id"] == "reauth_downgrade"
    assert not device.sent_of("auth")
    assert entry.data["encrypted"] is True


async def test_reconfigure_aborts_on_downgrade(hass: HomeAssistant, device: FakeDevice) -> None:
    device.pin = "1234"
    entry = make_entry(token="ab" * 16, encrypted=True)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"host": "10.1.1.1", "port": 80})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "downgrade"
    assert entry.data["host"] == HOST
    assert entry.data["encrypted"] is True
