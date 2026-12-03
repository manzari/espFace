"""Date and time entities: settable `datetime` widgets in datetime mode (unix seconds)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
from homeassistant.util import dt as dt_util

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity, unix_seconds


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.DATETIME, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> DateTimeEntity:
    return EspFaceDateTime(device, key, spec)


class EspFaceDateTime(WidgetEntity, DateTimeEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = dt_util.utc_from_timestamp(secs) if secs is not None else None

    async def async_set_value(self, value: datetime) -> None:
        await self.device.async_set(self.widget_id, int(value.timestamp()))
