"""Time entities: settable `datetime` widgets in time mode (seconds since local midnight, like Datetime.tsx)."""

from __future__ import annotations

from datetime import time
from typing import Any

from homeassistant.components.time import TimeEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity, seconds_to_time, time_to_seconds, unix_seconds


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.TIME, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> TimeEntity:
    return EspFaceTime(device, key, spec)


class EspFaceTime(WidgetEntity, TimeEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = seconds_to_time(secs) if secs is not None else None

    async def async_set_value(self, value: time) -> None:
        await self.device.async_set(self.widget_id, time_to_seconds(value))
