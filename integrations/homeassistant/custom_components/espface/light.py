"""Lights: settable `color` widgets (value 0xRRGGBB) as RGB lights."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_RGB_COLOR, ColorMode, LightEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .client import is_number
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity

WHITE = (255, 255, 255)


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.LIGHT, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> LightEntity:
    return ColorLight(device, key, spec)


def split(value: int) -> tuple[int, int, int]:
    return (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF


def full_brightness(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """The color scaled so its largest channel is 255."""
    top = max(rgb)
    return WHITE if top == 0 else tuple(round(c * 255 / top) for c in rgb)  # type: ignore[return-value]


def compose(rgb: tuple[int, int, int], brightness: int) -> int:
    r, g, b = (max(0, min(255, round(c * brightness / 255))) for c in full_brightness(rgb))
    return (r << 16) | (g << 8) | b


class ColorLight(WidgetEntity, LightEntity):
    """On when the value is not black; brightness is the largest channel, the color is the value at full brightness."""

    control = True
    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}  # noqa: RUF012

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._last_on: int | None = None
        super().__init__(device, key, spec)

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        if not is_number(value):
            self._attr_is_on = None
            self._attr_brightness = None
            self._attr_rgb_color = None
            return
        rgb = split(max(0, min(0xFFFFFF, round(value))))
        self._attr_is_on = max(rgb) > 0
        if self._attr_is_on:
            self._last_on = (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]
            self._attr_brightness = max(rgb)
            self._attr_rgb_color = full_brightness(rgb)
        else:
            self._attr_brightness = None
            self._attr_rgb_color = None

    async def async_turn_on(self, **kwargs: Any) -> None:
        last = split(self._last_on) if self._last_on is not None else WHITE
        rgb = tuple(kwargs.get(ATTR_RGB_COLOR) or last)
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        if brightness is None:
            brightness = max(last)
        value = compose(rgb, int(brightness)) if max(rgb) > 0 else 0  # type: ignore[arg-type]
        await self.device.async_set(self.widget_id, value)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.device.async_set(self.widget_id, 0)
