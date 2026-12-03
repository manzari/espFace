"""Date entities: settable `datetime` widgets in date mode (local midnight in unix seconds, like Datetime.tsx)."""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.date import DateEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity, date_to_seconds, local_date, unix_seconds


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.DATE, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> DateEntity:
    return EspFaceDate(device, key, spec)


class EspFaceDate(WidgetEntity, DateEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = local_date(secs) if secs is not None else None

    async def async_set_value(self, value: date) -> None:
        await self.device.async_set(self.widget_id, date_to_seconds(value))
