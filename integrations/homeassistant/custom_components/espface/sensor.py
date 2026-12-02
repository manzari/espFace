"""Sensors: gauge, progress, label, display and read-only widgets, plus `sys info` diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory, Platform, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
from homeassistant.util import dt as dt_util

from . import EspFaceConfigEntry
from .client import DeviceState, is_number
from .device import EspFaceDevice
from .entity import EntitySpec, SystemEntity, WidgetEntity, unique_option_labels

# Only units that name one quantity get a device class; `%` and the rest get none.
UNIT_DEVICE_CLASS: dict[str, SensorDeviceClass] = {
    "°C": SensorDeviceClass.TEMPERATURE,
    "°F": SensorDeviceClass.TEMPERATURE,
    "K": SensorDeviceClass.TEMPERATURE,
    "V": SensorDeviceClass.VOLTAGE,
    "mV": SensorDeviceClass.VOLTAGE,
    "A": SensorDeviceClass.CURRENT,
    "mA": SensorDeviceClass.CURRENT,
    "W": SensorDeviceClass.POWER,
    "kW": SensorDeviceClass.POWER,
    "Wh": SensorDeviceClass.ENERGY,
    "kWh": SensorDeviceClass.ENERGY,
    "hPa": SensorDeviceClass.PRESSURE,
    "mbar": SensorDeviceClass.PRESSURE,
    "Pa": SensorDeviceClass.PRESSURE,
    "lx": SensorDeviceClass.ILLUMINANCE,
    "dBm": SensorDeviceClass.SIGNAL_STRENGTH,
    "Hz": SensorDeviceClass.FREQUENCY,
}

RESET_REASONS = ["power", "button", "sw", "ota", "panic", "wdt", "brownout", "other"]
MAX_STATE = 255


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.SENSOR, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> SensorEntity:
    if spec.kind in SYS_SENSORS:
        return SysSensor(device, key, spec)
    if spec.kind == "enum":
        return EnumSensor(device, key, spec)
    if spec.kind == "text":
        return TextSensor(device, key, spec)
    return NumericSensor(device, key, spec)


def unit_of(w: dict[str, Any]) -> str | None:
    unit = w.get("unit")
    return unit if isinstance(unit, str) and unit else None


class NumericSensor(WidgetEntity, SensorEntity):
    """A number with optional unit; anything that is not a number shows as unknown."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        unit = unit_of(w)
        device_class = UNIT_DEVICE_CLASS.get(unit or "")
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        # Energy only allows total state classes in HA.
        self._attr_state_class = SensorStateClass.TOTAL if device_class is SensorDeviceClass.ENERGY else SensorStateClass.MEASUREMENT
        self._attr_native_value = value if is_number(value) else None


class TextSensor(WidgetEntity, SensorEntity):
    """Shows whatever arrives as text."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        if value is None or isinstance(value, (dict, list)):
            text = None
        elif isinstance(value, bool):
            text = "true" if value else "false"
        else:
            text = str(value)
        self._attr_native_value = text if text is None or len(text) <= MAX_STATE else None


class EnumSensor(WidgetEntity, SensorEntity):
    """A read-only select: the value is an index into `opts`."""

    _attr_device_class = SensorDeviceClass.ENUM

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        options = unique_option_labels(w.get("opts"))
        self._attr_options = options
        valid = isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(options)
        self._attr_native_value = options[value] if valid else None


@dataclass(frozen=True, kw_only=True)
class SysSensorDescription(SensorEntityDescription):
    value_fn: Callable[[DeviceState], Any]


def _info_number(field: str) -> Callable[[DeviceState], Any]:
    return lambda d: d.info.get(field) if is_number(d.info.get(field)) else None


def _boot_time(d: DeviceState) -> datetime | None:
    return dt_util.utc_from_timestamp(round(d.boot_time)) if d.boot_time is not None else None


def _reset_reason(d: DeviceState) -> str | None:
    rr = d.info.get("rr")
    return rr if rr in RESET_REASONS else None


def _ip(d: DeviceState) -> str | None:
    ip = d.info.get("ip")
    return ip if isinstance(ip, str) and ip else None


SYS_SENSORS: dict[str, SysSensorDescription] = {
    "sys-rssi": SysSensorDescription(
        key="rssi",
        translation_key="rssi",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_info_number("rssi"),
    ),
    "sys-ip": SysSensorDescription(key="ip", translation_key="ip_address", value_fn=_ip),
    "sys-boot": SysSensorDescription(
        key="boot", translation_key="boot_time", device_class=SensorDeviceClass.TIMESTAMP, value_fn=_boot_time
    ),
    "sys-heap": SysSensorDescription(
        key="heap",
        translation_key="free_heap",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=_info_number("heap"),
    ),
    "sys-reset": SysSensorDescription(
        key="reset",
        translation_key="reset_reason",
        device_class=SensorDeviceClass.ENUM,
        options=RESET_REASONS,
        entity_registry_enabled_default=False,
        value_fn=_reset_reason,
    ),
    "sys-clients": SysSensorDescription(
        key="clients",
        translation_key="clients",
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=_info_number("clients"),
    ),
}


class SysSensor(SystemEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: SysSensorDescription

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self.entity_description = SYS_SENSORS[key]
        super().__init__(device, key, spec)

    def _refresh(self) -> None:
        self._attr_native_value = self.entity_description.value_fn(self.device.client.device)
