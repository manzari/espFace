"""Switches: settable `switch` widgets and one per option of a settable `flags` widget."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .client import is_number
from .device import EspFaceDevice
from .entity import EntitySpec, FlagEntity, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.SWITCH, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> SwitchEntity:
    return FlagSwitch(device, key, spec) if spec.kind == "flag" else EspFaceSwitch(device, key, spec)


class EspFaceSwitch(WidgetEntity, SwitchEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_is_on = value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.device.async_set(self.key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.device.async_set(self.key, False)


class FlagSwitch(FlagEntity, SwitchEntity):
    """Sends the device's last mask with this bit changed; the state follows the echo."""

    control = True

    async def _set_bit(self, on: bool) -> None:
        value = self.value
        mask = int(value) & 0xFFFFFFFF if is_number(value) else 0
        mask = mask | (1 << self.bit) if on else mask & ~(1 << self.bit)
        await self.device.async_set(self.widget_id, mask)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_bit(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_bit(False)
