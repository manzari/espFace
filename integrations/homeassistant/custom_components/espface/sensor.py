"""Sensors: gauge, progress, label, display, chart series and read-only widgets, plus `sys info` diagnostics."""

from __future__ import annotations

import time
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
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from . import EspFaceConfigEntry
from .client import DeviceState, is_number
from .const import CHART_MIN_INTERVAL_S
from .device import EspFaceDevice, points_key
from .entity import (
    UNIT_DEVICE_CLASS,
    EntitySpec,
    SystemEntity,
    WidgetEntity,
    chart_series,
    default_state_class,
    local_date,
    resolve_hint,
    seconds_to_time,
    unique_option_labels,
    unit_of,
    unix_seconds,
)

RESET_REASONS = ["power", "button", "sw", "ota", "panic", "wdt", "brownout", "other"]
MAX_STATE = 255


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.SENSOR, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> SensorEntity:
    if spec.kind in SYS_SENSORS:
        return SysSensor(device, key, spec)
    cls = {
        "enum": EnumSensor,
        "text": TextSensor,
        "chart": ChartSensor,
        "color": ColorSensor,
        "timestamp": TimestampSensor,
        "date": DateSensor,
        "time": TimeSensor,
    }.get(spec.kind, NumericSensor)
    return cls(device, key, spec)


def numeric_classes(w: dict[str, Any], kind: str = "numeric") -> tuple[SensorDeviceClass | None, SensorStateClass | None]:
    """Device class from the `ha` hint or the unit, state class from the hint or the device class."""
    hint = resolve_hint(Platform.SENSOR, kind, w)
    device_class = SensorDeviceClass(hint.dc) if hint.dc else UNIT_DEVICE_CLASS.get(unit_of(w) or "")
    state_class = SensorStateClass(hint.sc) if hint.sc else default_state_class(device_class)
    return device_class, state_class


class NumericSensor(WidgetEntity, SensorEntity):
    """A number with optional unit; anything that is not a number shows as unknown."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_native_unit_of_measurement = unit_of(w)
        self._attr_device_class, self._attr_state_class = numeric_classes(w)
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


class ColorSensor(WidgetEntity, SensorEntity):
    """A read-only `color`: #rrggbb."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        self._attr_native_value = f"#{max(0, min(0xFFFFFF, round(value))):06x}" if is_number(value) else None


class TimestampSensor(WidgetEntity, SensorEntity):
    """A read-only `datetime`: unix seconds."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = dt_util.utc_from_timestamp(secs) if secs is not None else None


class DateSensor(WidgetEntity, SensorEntity):
    """A read-only `datetime` in date mode: local midnight in unix seconds (Datetime.tsx)."""

    _attr_device_class = SensorDeviceClass.DATE

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = local_date(secs) if secs is not None else None


class TimeSensor(WidgetEntity, SensorEntity):
    """A read-only `datetime` in time mode: seconds since local midnight, shown as HH:MM:SS."""

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        secs = unix_seconds(value)
        self._attr_native_value = seconds_to_time(secs).isoformat() if secs is not None else None


class ChartSensor(WidgetEntity, SensorEntity):
    """One series of a `chart`: the newest point, written at most once per second."""

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._last_write = 0.0
        self._pending: CALLBACK_TYPE | None = None
        super().__init__(device, key, spec)

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        series = dict(chart_series(w))
        self._attr_name = f"{self.label} {series.get(self.sub, self.sub)}"
        self._attr_native_unit_of_measurement = unit_of(w)
        self._attr_device_class, self._attr_state_class = numeric_classes(w, "chart")
        point = self.device.client.model.charts.get(self.widget_id, {}).get(self.sub)
        self._attr_native_value = point[1] if point else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.device.subscribe(points_key(self.widget_id, self.sub), self._handle_point))
        self.async_on_remove(self._cancel_pending)

    @callback
    def _handle_update(self) -> None:
        self._cancel_pending()
        self._write_now()

    @callback
    def _handle_point(self) -> None:
        if self._pending is not None:
            return
        wait = self._last_write + CHART_MIN_INTERVAL_S - time.monotonic()
        if wait <= 0:
            self._write_now()
        else:
            self._pending = async_call_later(self.hass, wait, self._flush)

    @callback
    def _flush(self, _now: datetime) -> None:
        self._pending = None
        self._write_now()

    @callback
    def _write_now(self) -> None:
        self._last_write = time.monotonic()
        self._refresh()
        self.async_write_ha_state()

    @callback
    def _cancel_pending(self) -> None:
        if self._pending is not None:
            self._pending()
            self._pending = None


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
