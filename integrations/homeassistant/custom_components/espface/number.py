"""Numbers: settable `slider` (slider mode) and `number` (box mode) widgets."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .client import is_number
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity, resolve_hint, unit_of


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.NUMBER, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> NumberEntity:
    return EspFaceNumber(device, key, spec)


def _num(w: dict[str, Any], key: str, default: float) -> float:
    v = w.get(key)
    return float(v) if is_number(v) else default


class EspFaceNumber(WidgetEntity, NumberEntity):
    control = True

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_mode = NumberMode.SLIDER if self.spec.kind == "slider" else NumberMode.BOX
        self._attr_native_min_value = _num(w, "min", 0.0)
        self._attr_native_max_value = _num(w, "max", 100.0)
        step = _num(w, "step", 1.0)
        self._attr_native_step = step if step > 0 else 1.0
        self._attr_native_unit_of_measurement = unit_of(w)
        dc = resolve_hint(Platform.NUMBER, self.spec.kind, w).dc
        self._attr_device_class = NumberDeviceClass(dc) if dc else None
        self._attr_native_value = value if is_number(value) else None

    async def async_set_native_value(self, value: float) -> None:
        await self.device.async_set(self.key, value)
