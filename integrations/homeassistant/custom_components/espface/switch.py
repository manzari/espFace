"""Switches: settable `switch` widgets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.SWITCH, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> SwitchEntity:
    return EspFaceSwitch(device, key, spec)


class EspFaceSwitch(WidgetEntity, SwitchEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_is_on = value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.device.async_set(self.key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.device.async_set(self.key, False)
