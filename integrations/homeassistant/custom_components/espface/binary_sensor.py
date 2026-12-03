"""Binary sensors: `led`, read-only `switch` and one per option of a read-only `flags` widget."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .client import is_number
from .device import EspFaceDevice
from .entity import EntitySpec, FlagEntity, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.BINARY_SENSOR, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> BinarySensorEntity:
    cls = {"led": LedBinarySensor, "flag": FlagBinarySensor}.get(spec.kind, SwitchBinarySensor)
    return cls(device, key, spec)


class SwitchBinarySensor(WidgetEntity, BinarySensorEntity):
    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_is_on = value if isinstance(value, bool) else None


class FlagBinarySensor(FlagEntity, BinarySensorEntity):
    pass


class LedBinarySensor(WidgetEntity, BinarySensorEntity):
    """On/off LED; an `rgb` LED is on when its color is not black and reports the color."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        attrs: dict[str, Any] | None = None
        if isinstance(value, bool):
            is_on: bool | None = value
        elif is_number(value):
            is_on = value != 0
            if w.get("rgb"):
                rgb = int(value) & 0xFFFFFF
                attrs = {"rgb_color": [(rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF]}
        else:
            is_on = None
        self._attr_is_on = is_on
        self._attr_extra_state_attributes = attrs
