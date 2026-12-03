"""Firmware update: the latest GitHub release of the sketch's `repo`, installed with `sys ota.url` (web/src/sys/ota.ts).

Disabled by default: enabling the entity is the opt-in to contact GitHub. While disabled no request is made.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
from homeassistant.helpers.event import async_track_time_interval

from . import EspFaceConfigEntry
from .client import Release, compare_versions, pick_release, valid_repo
from .client import release_url as github_release_url
from .const import DOMAIN, RELEASE_INTERVAL_S, RELEASE_TIMEOUT_S
from .device import EspFaceDevice
from .entity import CATEGORIES, FIRMWARE_KEY, EntitySpec, SystemEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.UPDATE, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> UpdateEntity:
    return FirmwareUpdate(device, key, spec)


class FirmwareUpdate(SystemEntity, UpdateEntity):
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_translation_key = "firmware"
    _attr_entity_registry_enabled_default = False

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._release: Release | None = None
        self._checked_repo: str | None = None
        self._failing = False
        self._installing = False
        self._check_task: asyncio.Task[None] | None = None
        self._attr_entity_category = CATEGORIES[spec.category or "diag"]
        super().__init__(device, key, spec)

    @property
    def repo(self) -> str | None:
        return valid_repo(self.device.client.device.info.get("repo"))

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        return compare_versions(latest_version, installed_version) > 0

    def _refresh(self) -> None:
        rel = self._release
        dev = self.device.client.device
        self._attr_installed_version = dev.firmware
        self._attr_latest_version = rel.version if rel else None
        self._attr_release_url = rel.page if rel else None
        features = UpdateEntityFeature(0)
        if rel and rel.url and dev.has_cap("otaurl"):
            features |= UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS
        self._attr_supported_features = features
        ota = self.device.client.ota
        self._attr_in_progress = self._installing
        self._attr_update_percentage = ota.pct if self._installing and ota is not None else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.device.subscribe(FIRMWARE_KEY, self._handle_update))
        self.async_on_remove(
            async_track_time_interval(self.hass, self._scheduled_check, timedelta(seconds=RELEASE_INTERVAL_S), name="espface release check")
        )
        self.async_on_remove(self._cancel_check)
        self._start_check()

    @callback
    def _handle_update(self) -> None:
        if self.repo != self._checked_repo:
            self._start_check()
        super()._handle_update()

    @callback
    def _scheduled_check(self, _now: datetime) -> None:
        self._start_check()

    @callback
    def _start_check(self) -> None:
        if self.hass is None or (self._check_task is not None and not self._check_task.done()):
            return
        self._checked_repo = self.repo
        self._check_task = self.hass.async_create_task(self._async_check(), f"espface release check {self.device.device_id}")

    @callback
    def _cancel_check(self) -> None:
        if self._check_task is not None:
            self._check_task.cancel()

    async def _async_check(self) -> None:
        """Latest release of the repo; errors and rate limits keep the last result and are logged once at debug."""
        repo = self._checked_repo
        if repo is None:
            return
        try:
            async with async_get_clientsession(self.hass).get(
                github_release_url(repo),
                headers={"Accept": "application/vnd.github+json"},
                timeout=aiohttp.ClientTimeout(total=RELEASE_TIMEOUT_S),
            ) as resp:
                if resp.status != 200:
                    raise ValueError(f"GitHub answered {resp.status}")
                rel = pick_release(await resp.json(content_type=None))
            if rel is None:
                raise ValueError("no release found")
        except (TimeoutError, aiohttp.ClientError, ValueError) as err:
            if not self._failing:
                _LOGGER.debug("%s: release check for %s failed: %s", self.device.name, repo, err)
            self._failing = True
            return
        self._failing = False
        self._release = rel
        self._handle_update()

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        rel = self._release
        if rel is None or rel.url is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_firmware_asset")
        self._installing = True
        self._handle_update()
        try:
            result = await self.device.async_ota_url(rel.url)
        finally:
            self._installing = False
            self._handle_update()
        if not result.ok:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="ota_failed",
                translation_placeholders={"name": self.device.name, "message": result.msg or "unknown error"},
            )
