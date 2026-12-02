"""Widget-to-entity mapping and the base entity classes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN

if TYPE_CHECKING:
    from .device import EspFaceDevice

SYS_KEY = "@sys"


@dataclass(frozen=True)
class EntitySpec:
    platform: Platform
    kind: str


def widget_spec(w: dict[str, Any]) -> EntitySpec | None:
    """Which entity a widget becomes; None for types this version does not expose."""
    ty = w.get("ty")
    ro = bool(w.get("ro"))
    if ty in ("gauge", "progress"):
        return EntitySpec(Platform.SENSOR, "numeric")
    if ty in ("label", "display"):
        return EntitySpec(Platform.SENSOR, "numeric" if w.get("unit") else "text")
    if ty == "switch":
        return EntitySpec(Platform.BINARY_SENSOR, "switch") if ro else EntitySpec(Platform.SWITCH, "switch")
    if ty == "led":
        return EntitySpec(Platform.BINARY_SENSOR, "led")
    if ty in ("slider", "number"):
        return EntitySpec(Platform.SENSOR, "numeric") if ro else EntitySpec(Platform.NUMBER, ty)
    if ty == "select":
        return EntitySpec(Platform.SENSOR, "enum") if ro else EntitySpec(Platform.SELECT, "select")
    if ty in ("text", "textarea"):
        # The device sends secret values in clear; HA would keep them in its history.
        if w.get("secret"):
            return None
        return EntitySpec(Platform.SENSOR, "text") if ro else EntitySpec(Platform.TEXT, "text")
    if ty == "button":
        return EntitySpec(Platform.BUTTON, "button")
    return None


# Diagnostic entities from `sys`: key -> (spec, capability). Keys contain "-", which widget ids cannot.
SYSTEM_SPECS: dict[str, tuple[EntitySpec, str]] = {
    "sys-rssi": (EntitySpec(Platform.SENSOR, "sys-rssi"), "info"),
    "sys-ip": (EntitySpec(Platform.SENSOR, "sys-ip"), "info"),
    "sys-boot": (EntitySpec(Platform.SENSOR, "sys-boot"), "info"),
    "sys-heap": (EntitySpec(Platform.SENSOR, "sys-heap"), "info"),
    "sys-reset": (EntitySpec(Platform.SENSOR, "sys-reset"), "info"),
    "sys-clients": (EntitySpec(Platform.SENSOR, "sys-clients"), "info"),
    "sys-restart": (EntitySpec(Platform.BUTTON, "sys-restart"), "reboot"),
}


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
    """An entity for one widget of the device UI."""

    # Control entities are unavailable while the widget is disabled (`dis`); sensors keep reporting.
    control = False

    @property
    def widget(self) -> dict[str, Any]:
        return self.device.client.model.widgets.get(self.key) or {}

    @property
    def value(self) -> Any:
        return self.device.client.model.values.get(self.key)

    @property
    def available(self) -> bool:
        w = self.widget
        if not self.device.connected or not w or w.get("vis", True) is False:
            return False
        return not (self.control and w.get("dis"))

    def _refresh(self) -> None:
        lbl = self.widget.get("lbl")
        self._attr_name = str(lbl) if lbl not in (None, "") else self.key
        self._refresh_widget(self.widget, self.value)

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        """Subclasses map widget props and value to entity attributes."""


class SystemEntity(EspFaceEntity):
    """A diagnostic entity fed by `sys info` and the connection state."""

    @property
    def listen_key(self) -> str:
        return SYS_KEY

    @property
    def available(self) -> bool:
        return self.device.connected
