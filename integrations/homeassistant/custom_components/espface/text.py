"""Texts: settable `text` and `textarea` widgets (never `secret` ones)."""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity

MAX_STATE = 255


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.TEXT, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> TextEntity:
    return EspFaceText(device, key, spec)


def _pattern(w: dict[str, Any]) -> re.Pattern[str] | None:
    """The widget's `re` when Python can compile it (it is written for JavaScript)."""
    expr = w.get("re")
    if not isinstance(expr, str) or not expr:
        return None
    try:
        return re.compile(expr)
    except re.error:
        return None


class EspFaceText(WidgetEntity, TextEntity):
    control = True
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        maxlen = w.get("maxlen")
        limit = min(maxlen, MAX_STATE) if isinstance(maxlen, int) and not isinstance(maxlen, bool) and maxlen > 0 else MAX_STATE
        pattern = _pattern(w)
        self._attr_native_max = limit
        self._attr_pattern = pattern.pattern if pattern else None
        # HA raises on a state that breaks max length or pattern, so such values show as unknown.
        fits = isinstance(value, str) and len(value) <= limit and (pattern is None or pattern.match(value) is not None)
        self._attr_native_value = value if fits else None

    async def async_set_value(self, value: str) -> None:
        await self.device.async_set(self.key, value)
