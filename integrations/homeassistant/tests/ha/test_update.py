"""Firmware update entity: GitHub release check (mocked), install with `sys ota.url`, progress and failures."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from tests.fakes import FakeDevice
from tests.ha.conftest import eid, settle, setup_entry, state, until

API = "https://api.github.com/repos/acme/boiler/releases/latest"
RELEASE: dict[str, Any] = {
    "tag_name": "v1.3.0",
    "html_url": "https://github.com/acme/boiler/releases/tag/v1.3.0",
    "assets": [{"name": "boiler.bin", "browser_download_url": "https://github.com/acme/boiler/releases/download/v1.3.0/boiler.bin"}],
}


@pytest.fixture
def device() -> FakeDevice:
    dev = FakeDevice(caps=["info", "otaurl"])
    dev.info["repo"] = "acme/boiler"
    return dev


def start_install(hass: HomeAssistant, entity_id: str) -> asyncio.Task[None]:
    return asyncio.create_task(hass.services.async_call("update", "install", {ATTR_ENTITY_ID: entity_id}, blocking=True))


async def poll(cond: Callable[[], bool], timeout: float = 3.0) -> None:
    """Like `until` without hass.async_block_till_done(), which would wait for the running install."""
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.01)


async def enable(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    entity_id = eid(hass, "update", "sys-firmware")
    assert entity_id
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    return entity_id


async def test_disabled_by_default_and_silent(hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(API, json=RELEASE)
    await setup_entry(hass)
    reg = er.async_get(hass).async_get(eid(hass, "update", "sys-firmware"))
    assert reg.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert reg.entity_category == "config"
    await asyncio.sleep(0.05)
    await settle(hass)
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize("repo", [None, "not a repo", "a/../b"])
async def test_no_update_entity_without_repo(hass: HomeAssistant, device: FakeDevice, repo: str | None) -> None:
    device.info["repo"] = repo
    await setup_entry(hass)
    assert eid(hass, "update", "sys-firmware") is None


async def test_check_and_install(hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(API, json=RELEASE)
    entry = await setup_entry(hass)
    update = await enable(hass, entry)
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
    assert aioclient_mock.call_count == 1
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert str(url) == API
    assert headers["Accept"] == "application/vnd.github+json"
    st = hass.states.get(update)
    assert st.state == STATE_ON
    assert st.attributes["installed_version"] == "1.0.0"
    assert st.attributes["release_url"] == RELEASE["html_url"]
    assert st.attributes["supported_features"] == 5
    assert st.attributes["device_class"] == "firmware"

    install = start_install(hass, update)
    await poll(lambda: bool([m for m in device.sent_of("sys") if m.get("cmd") == "ota.url"]))
    assert [m for m in device.sent_of("sys") if m.get("cmd") == "ota.url"] == [
        {"t": "sys", "cmd": "ota.url", "url": RELEASE["assets"][0]["browser_download_url"]}
    ]
    await poll(lambda: hass.states.get(update).attributes["in_progress"] is True)
    device.push({"t": "sys", "cmd": "ota.progress", "pct": 40})
    await poll(lambda: hass.states.get(update).attributes["update_percentage"] == 40)
    device.push({"t": "sys", "cmd": "ota.done", "ok": True})
    await install
    await settle(hass)
    st = hass.states.get(update)
    assert st.attributes["in_progress"] is False
    assert st.attributes["update_percentage"] is None


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ({"t": "sys", "cmd": "ota.done", "ok": False, "msg": "bad image"}, "bad image"),
        ({"t": "err", "code": 10, "msg": "download failed", "ref": "ota.url"}, "download failed"),
    ],
)
async def test_install_failure_raises(
    hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker, reply: dict[str, Any], message: str
) -> None:
    aioclient_mock.get(API, json=RELEASE)
    entry = await setup_entry(hass)
    update = await enable(hass, entry)
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
    install = start_install(hass, update)
    await poll(lambda: hass.states.get(update).attributes["in_progress"] is True)
    device.push(reply)
    with pytest.raises(HomeAssistantError) as err:
        await install
    assert err.value.translation_key == "ota_failed"
    assert err.value.translation_placeholders["message"] == message
    await settle(hass)
    assert hass.states.get(update).attributes["in_progress"] is False


async def test_no_install_without_otaurl_or_asset(hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    device.caps = ["info"]
    aioclient_mock.get(API, json=RELEASE)
    entry = await setup_entry(hass)
    reg = er.async_get(hass).async_get(eid(hass, "update", "sys-firmware"))
    assert reg.entity_category == "diagnostic"
    update = await enable(hass, entry)
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
    assert hass.states.get(update).attributes["supported_features"] == 0

    device.caps = ["info", "otaurl"]
    aioclient_mock.clear_requests()
    aioclient_mock.get(API, json={**RELEASE, "assets": [{"name": "notes.txt", "browser_download_url": "x"}]})
    await hass.config_entries.async_reload(entry.entry_id)
    await until(hass, lambda: aioclient_mock.call_count == 1)
    await settle(hass)
    st = hass.states.get(update)
    assert (st.state, st.attributes["supported_features"]) == (STATE_ON, 0)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("update", "install", {ATTR_ENTITY_ID: update}, blocking=True)
    assert not [m for m in device.sent_of("sys") if m.get("cmd") == "ota.url"]


async def test_github_errors_keep_the_last_result(
    hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="custom_components.espface.update")
    device.fw = "1.3.0"
    aioclient_mock.get(API, json=RELEASE)
    with patch("custom_components.espface.update.RELEASE_INTERVAL_S", 0.05):
        entry = await setup_entry(hass)
        update = await enable(hass, entry)
        await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
        assert hass.states.get(update).state == STATE_OFF

        for failure in ({"status": 403}, {"exc": aiohttp.ClientError()}, {"exc": TimeoutError()}, {"json": {"message": "x"}}):
            aioclient_mock.clear_requests()
            aioclient_mock.get(API, **failure)
            await until(hass, lambda: aioclient_mock.call_count >= 2)
            st = hass.states.get(update)
            assert (st.state, st.attributes["latest_version"]) == (STATE_OFF, "v1.3.0")
        assert caplog.text.count("release check for acme/boiler failed") == 1

        aioclient_mock.clear_requests()
        aioclient_mock.get(API, json={**RELEASE, "tag_name": "v1.5.0"})
        await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.5.0")
        assert hass.states.get(update).state == STATE_ON
        aioclient_mock.clear_requests()
        aioclient_mock.get(API, status=500)
        await until(hass, lambda: aioclient_mock.call_count >= 1)
        await settle(hass)
        assert caplog.text.count("release check for acme/boiler failed") == 2


async def test_repo_change_checks_again(hass: HomeAssistant, device: FakeDevice, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(API, json=RELEASE)
    other = "https://api.github.com/repos/acme/other/releases/latest"
    aioclient_mock.get(other, json={**RELEASE, "tag_name": "v2.0.0"})
    entry = await setup_entry(hass)
    update = await enable(hass, entry)
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v1.3.0")
    device.info["repo"] = "acme/other"
    device.drop_all()
    await until(hass, lambda: hass.states.get(update).attributes.get("latest_version") == "v2.0.0")
    assert state(hass, "update", "sys-firmware").attributes["installed_version"] == "1.0.0"
