"""The espFace integration: ESP32 devices that describe their control UI over the espFace protocol."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.typing import ConfigType

from .const import CONF_DEVICE_ID, DOMAIN, PLATFORMS
from .device import EspFaceDevice, issue_id
from .services import async_setup_services

type EspFaceConfigEntry = ConfigEntry[EspFaceDevice]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry) -> bool:
    device = EspFaceDevice(hass, entry)
    await device.async_start()
    entry.runtime_data = device
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        device.async_mark_running()
        await device.async_sync_entities()
    except BaseException:
        await device.async_stop()
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EspFaceConfigEntry) -> bool:
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: EspFaceConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry.data[CONF_DEVICE_ID]))
