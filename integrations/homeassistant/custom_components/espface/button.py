"""Buttons: `button` widgets send `ev`; with the `reboot` capability a restart button."""

from __future__ import annotations

import asyncio

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .const import HOLD_RELEASE_S
from .device import EspFaceDevice
from .entity import EntitySpec, SystemEntity, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.BUTTON, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> ButtonEntity:
    if spec.kind == "sys-restart":
        return RestartButton(device, key, spec)
    return EspFaceButton(device, key, spec)


class EspFaceButton(WidgetEntity, ButtonEntity):
    control = True

    async def async_press(self) -> None:
        if self.widget.get("hold"):
            # A hold button is pressed and released; 200 ms reads as a short press on the device.
            await self.device.async_ev(self.key, 1)
            await asyncio.sleep(HOLD_RELEASE_S)
            await self.device.async_ev(self.key, 0)
        else:
            await self.device.async_ev(self.key)


class RestartButton(SystemEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.device.async_sys("reboot")
