"""Selects: settable `select` widgets; the protocol value is an index into `opts`."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity, unique_option_labels


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.SELECT, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> SelectEntity:
    return EspFaceSelect(device, key, spec)


class EspFaceSelect(WidgetEntity, SelectEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        options = unique_option_labels(w.get("opts"))
        self._attr_options = options
        valid = isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(options)
        self._attr_current_option = options[value] if valid else None

    async def async_select_option(self, option: str) -> None:
        await self.device.async_set(self.key, self.options.index(option))
