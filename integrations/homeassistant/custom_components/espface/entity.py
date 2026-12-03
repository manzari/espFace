"""Widget-to-entity mapping, the `ha` hint and the base entity classes."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from datetime import date
from datetime import time as dt_time
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.button import ButtonDeviceClass
from homeassistant.components.event import EventDeviceClass
from homeassistant.components.number import NumberDeviceClass
from homeassistant.components.number.const import DEVICE_CLASS_UNITS as NUMBER_UNITS
from homeassistant.components.sensor import (
    DEVICE_CLASS_STATE_CLASSES,
    NON_NUMERIC_DEVICE_CLASSES,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.components.sensor import DEVICE_CLASS_UNITS as SENSOR_UNITS
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.util import dt as dt_util

from .client import is_number
from .const import DOMAIN

if TYPE_CHECKING:
    from .device import EspFaceDevice

_LOGGER = logging.getLogger(__name__)

SYS_KEY = "@sys"
TOAST_KEY = "sys-toast"
DIALOG_KEY = "sys-dialog"
CONSOLE_KEY = "sys-console"
FIRMWARE_KEY = "sys-firmware"
MAX_FLAGS = 32
SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class EntitySpec:
    """What one entity is. A change of platform or kind replaces the entity; a hint change re-adds it."""

    platform: Platform
    kind: str
    device_class: str | None = None
    state_class: str | None = None
    category: str | None = None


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

DEVICE_CLASSES: dict[Platform, type[StrEnum]] = {
    Platform.BINARY_SENSOR: BinarySensorDeviceClass,
    Platform.BUTTON: ButtonDeviceClass,
    Platform.EVENT: EventDeviceClass,
    Platform.NUMBER: NumberDeviceClass,
    Platform.SENSOR: SensorDeviceClass,
    Platform.SWITCH: SwitchDeviceClass,
}
NUMERIC_SENSORS = ("numeric", "chart")
CATEGORIES = {"config": EntityCategory.CONFIG, "diag": EntityCategory.DIAGNOSTIC}
_DC = re.compile(r"[a-z0-9_]{1,32}")


def unit_of(w: dict[str, Any]) -> str | None:
    unit = w.get("unit")
    return unit if isinstance(unit, str) and unit else None


def datetime_mode(w: dict[str, Any]) -> str:
    mode = w.get("mode")
    return mode if mode in ("date", "time") else "datetime"


# `datetime` values (Datetime.tsx): datetime = unix seconds; date = local midnight in unix seconds;
# time = seconds since local midnight. "Local" is the time zone HA sends to the device in `time`.


def unix_seconds(value: Any) -> int | None:
    return int(value) if is_number(value) else None


def local_date(secs: int) -> date:
    return dt_util.as_local(dt_util.utc_from_timestamp(secs)).date()


def date_to_seconds(value: date) -> int:
    return int(dt_util.start_of_local_day(value).timestamp())


def seconds_to_time(secs: int) -> dt_time:
    s = secs % SECONDS_PER_DAY
    return dt_time(s // 3600, s // 60 % 60, s % 60)


def time_to_seconds(value: dt_time) -> int:
    return value.hour * 3600 + value.minute * 60 + value.second


def flag_options(w: dict[str, Any]) -> list[tuple[int, str]]:
    """(bit, label) per non-empty option; bit i is opts[i], at most 32 (Flags.tsx)."""
    opts = w.get("opts")
    if not isinstance(opts, list):
        return []
    out = []
    for i, o in enumerate(opts[:MAX_FLAGS]):
        if isinstance(o, (dict, list)) or o is None or isinstance(o, bool):
            continue
        if label := str(o).strip():
            out.append((i, label))
    return out


def chart_series(w: dict[str, Any]) -> list[tuple[str, str]]:
    """(series id, label) of a chart, first of each id."""
    series = w.get("series")
    out: dict[str, str] = {}
    for s in series if isinstance(series, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get("id"), str) or not s["id"] or s["id"] in out:
            continue
        lbl = s.get("lbl")
        out[s["id"]] = lbl if isinstance(lbl, str) and lbl else s["id"]
    return list(out.items())


# ---- the `ha` hint ----------------------------------------------------------------


@dataclass(frozen=True)
class Hint:
    dc: str | None = None
    sc: str | None = None
    cat: str | None = None
    hide: bool = False


def parse_hint(w: dict[str, Any]) -> Hint:
    ha = w.get("ha")
    if not isinstance(ha, dict):
        return Hint()
    dc, sc, cat = ha.get("dc"), ha.get("sc"), ha.get("cat")
    return Hint(
        dc=dc if isinstance(dc, str) and _DC.fullmatch(dc) else None,
        sc=sc if sc in ("measurement", "total", "total_increasing") else None,
        cat=cat if cat in CATEGORIES else None,
        hide=ha.get("hide") is True,
    )


def _valid_device_class(platform: Platform, kind: str, dc: str, unit: str | None) -> bool:
    """Valid for the platform, and for numeric sensors and numbers also for the unit (no HA unit warnings)."""
    if platform is Platform.SENSOR:
        if kind not in NUMERIC_SENSORS or dc not in SensorDeviceClass:
            return False
        cls = SensorDeviceClass(dc)
        return cls not in NON_NUMERIC_DEVICE_CLASSES and cls in SENSOR_UNITS and unit in SENSOR_UNITS[cls]
    if platform is Platform.NUMBER:
        return dc in NumberDeviceClass and NumberDeviceClass(dc) in NUMBER_UNITS and unit in NUMBER_UNITS[NumberDeviceClass(dc)]
    enum = DEVICE_CLASSES.get(platform)
    return enum is not None and dc in enum


def default_state_class(dc: SensorDeviceClass | None) -> SensorStateClass | None:
    """Measurement where HA allows it, else total (energy, gas, water)."""
    if dc is None:
        return SensorStateClass.MEASUREMENT
    allowed = DEVICE_CLASS_STATE_CLASSES.get(dc, set())
    order = (SensorStateClass.MEASUREMENT, SensorStateClass.TOTAL, SensorStateClass.TOTAL_INCREASING)
    return next((sc for sc in order if sc in allowed), None)


def resolve_hint(platform: Platform, kind: str, w: dict[str, Any], log: bool = False) -> Hint:
    """The parts of the widget's `ha` hint that fit this entity; the rest is dropped."""
    hint = parse_hint(w)
    wid = w.get("id")
    unit = unit_of(w)
    dc = hint.dc
    if dc is not None and not _valid_device_class(platform, kind, dc, unit):
        if log:
            _LOGGER.debug("%s: ha.dc %r does not fit a %s %s with unit %r, ignored", wid, dc, kind, platform.value, unit)
        dc = None
    sc = hint.sc
    if sc is not None:
        numeric = platform is Platform.SENSOR and kind in NUMERIC_SENSORS
        effective = SensorDeviceClass(dc) if dc else UNIT_DEVICE_CLASS.get(unit or "")
        allowed = DEVICE_CLASS_STATE_CLASSES.get(effective, set()) if effective else set(SensorStateClass)
        if not numeric or sc not in allowed:
            if log:
                _LOGGER.debug("%s: ha.sc %r does not fit this %s entity, ignored", wid, sc, platform.value)
            sc = None
    cat = hint.cat
    if cat == "config" and platform in (Platform.SENSOR, Platform.BINARY_SENSOR):
        if log:
            _LOGGER.debug("%s: ha.cat config is not allowed on a %s, ignored", wid, platform.value)
        cat = None
    return Hint(dc=dc, sc=sc, cat=cat)


# ---- widget to entities --------------------------------------------------------------


def _base_specs(wid: str, w: dict[str, Any]) -> dict[str, EntitySpec]:
    ty = w.get("ty")
    ro = bool(w.get("ro"))

    def one(platform: Platform, kind: str) -> dict[str, EntitySpec]:
        return {wid: EntitySpec(platform, kind)}

    if ty in ("gauge", "progress"):
        return one(Platform.SENSOR, "numeric")
    if ty in ("label", "display"):
        return one(Platform.SENSOR, "numeric" if w.get("unit") else "text")
    if ty == "switch":
        return one(Platform.BINARY_SENSOR, "switch") if ro else one(Platform.SWITCH, "switch")
    if ty == "led":
        return one(Platform.BINARY_SENSOR, "led")
    if ty in ("slider", "number"):
        return one(Platform.SENSOR, "numeric") if ro else one(Platform.NUMBER, ty)
    if ty == "select":
        return one(Platform.SENSOR, "enum") if ro else one(Platform.SELECT, "select")
    if ty in ("text", "textarea"):
        # The device sends secret values in clear; HA would keep them in its history.
        if w.get("secret"):
            return {}
        return one(Platform.SENSOR, "text") if ro else one(Platform.TEXT, "text")
    if ty == "button":
        return one(Platform.BUTTON, "button")
    if ty == "flags":
        platform = Platform.BINARY_SENSOR if ro else Platform.SWITCH
        return {f"{wid}-{bit}": EntitySpec(platform, "flag") for bit, _ in flag_options(w)}
    if ty == "color":
        return one(Platform.SENSOR, "color") if ro else one(Platform.LIGHT, "color")
    if ty == "datetime":
        mode = datetime_mode(w)
        if ro:
            return one(Platform.SENSOR, {"datetime": "timestamp", "date": "date", "time": "time"}[mode])
        return one({"datetime": Platform.DATETIME, "date": Platform.DATE, "time": Platform.TIME}[mode], mode)
    if ty == "chart":
        return {f"{wid}-{sid}": EntitySpec(Platform.SENSOR, "chart") for sid, _ in chart_series(w)}
    if ty == "image":
        return one(Platform.IMAGE, "image")
    if ty == "stream":
        return one(Platform.CAMERA, "stream")
    if ty == "log":
        return one(Platform.EVENT, "log")
    return {}


def widget_specs(wid: str, w: dict[str, Any]) -> dict[str, EntitySpec]:
    """Entities of one widget by key: the widget id, or `<id>-<sub>` for flags bits and chart series."""
    if parse_hint(w).hide:
        return {}
    out = {}
    for key, spec in _base_specs(wid, w).items():
        hint = resolve_hint(spec.platform, spec.kind, w, log=True)
        out[key] = replace(spec, device_class=hint.dc, state_class=hint.sc, category=hint.cat)
    return out


# Entities from `sys` and from device messages: key -> (spec, capability or None). Keys contain "-", which widget ids cannot.
SYSTEM_SPECS: dict[str, tuple[EntitySpec, str | None]] = {
    "sys-rssi": (EntitySpec(Platform.SENSOR, "sys-rssi"), "info"),
    "sys-ip": (EntitySpec(Platform.SENSOR, "sys-ip"), "info"),
    "sys-boot": (EntitySpec(Platform.SENSOR, "sys-boot"), "info"),
    "sys-heap": (EntitySpec(Platform.SENSOR, "sys-heap"), "info"),
    "sys-reset": (EntitySpec(Platform.SENSOR, "sys-reset"), "info"),
    "sys-clients": (EntitySpec(Platform.SENSOR, "sys-clients"), "info"),
    "sys-restart": (EntitySpec(Platform.BUTTON, "sys-restart"), "reboot"),
    TOAST_KEY: (EntitySpec(Platform.EVENT, TOAST_KEY), None),
    DIALOG_KEY: (EntitySpec(Platform.EVENT, DIALOG_KEY), None),
    CONSOLE_KEY: (EntitySpec(Platform.EVENT, CONSOLE_KEY), None),
}
SYSTEM_KEYS = frozenset({*SYSTEM_SPECS, FIRMWARE_KEY})


def unique_option_labels(opts: Any) -> list[str]:
    """HA needs unique option strings; repeated labels get a numeric suffix."""
    if not isinstance(opts, list):
        return []
    raw = [str(o) for o in opts]
    reserved = set(raw)
    seen: set[str] = set()
    out = []
    for label in raw:
        name = label
        n = 2
        while name in seen:
            name = f"{label} {n}"
            n += 1
            if name in reserved:
                name = label
        seen.add(name)
        out.append(name)
    return out


class EspFaceEntity(Entity):
    """An entity fed by one device; refreshes itself when the device notifies its key."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self.device = device
        self.key = key
        self.spec = spec
        self._attr_unique_id = device.unique_id(key)
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, device.device_id)})
        self._refresh()

    @property
    def listen_key(self) -> str:
        return self.key

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.device.subscribe(self.listen_key, self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self._refresh()
        self.async_write_ha_state()

    def _refresh(self) -> None:
        """Copy the device model into _attr_*; called before every state write."""


class WidgetEntity(EspFaceEntity):
    """An entity for one widget of the device UI, or for one part of it (`<widget id>-<sub>`)."""

    # Control entities are unavailable while the widget is disabled (`dis`); sensors keep reporting.
    control = False

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self.widget_id, _, self.sub = key.partition("-")
        if spec.category:
            self._attr_entity_category = CATEGORIES[spec.category]
        if spec.device_class and (enum := DEVICE_CLASSES.get(spec.platform)):
            self._attr_device_class = enum(spec.device_class)
        super().__init__(device, key, spec)

    @property
    def listen_key(self) -> str:
        return self.widget_id

    @property
    def widget(self) -> dict[str, Any]:
        return self.device.client.model.widgets.get(self.widget_id) or {}

    @property
    def value(self) -> Any:
        return self.device.client.model.values.get(self.widget_id)

    @property
    def label(self) -> str:
        lbl = self.widget.get("lbl")
        return str(lbl) if lbl not in (None, "") else self.widget_id

    @property
    def available(self) -> bool:
        w = self.widget
        if not self.device.connected or not w or w.get("vis", True) is False:
            return False
        return not (self.control and w.get("dis"))

    def _refresh(self) -> None:
        self._attr_name = self.label
        self._refresh_widget(self.widget, self.value)

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        """Subclasses map widget props and value to entity attributes."""


class FlagEntity(WidgetEntity):
    """One option of a `flags` widget: key `<widget id>-<bit>`, named "<widget label> <option label>"."""

    _attr_is_on: bool | None

    @property
    def bit(self) -> int:
        return int(self.sub)

    def _refresh(self) -> None:
        option = dict(flag_options(self.widget)).get(self.bit, self.sub)
        self._attr_name = f"{self.label} {option}"
        value = self.value
        self._attr_is_on = bool((int(value) >> self.bit) & 1) if is_number(value) else None


class SystemEntity(EspFaceEntity):
    """A diagnostic entity fed by `sys info` and the connection state."""

    @property
    def listen_key(self) -> str:
        return SYS_KEY

    @property
    def available(self) -> bool:
        return self.device.connected
