"""Images: `image` widgets. `src` resolves like the web renderer: relative to the device, absolute, or a data URL."""

from __future__ import annotations

from typing import Any

from homeassistant.components.image import ImageEntity
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform
from homeassistant.util import dt as dt_util

from . import EspFaceConfigEntry
from .client import decode_data_url, resolve_src
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.IMAGE, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> ImageEntity:
    return EspFaceImage(device, key, spec)


class EspFaceImage(WidgetEntity, ImageEntity):
    """Home Assistant fetches the URL itself; a changed `src` bumps image_last_updated."""

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        ImageEntity.__init__(self, device.hass)
        self._src: str | None = None
        self._data: tuple[str, bytes] | None = None
        WidgetEntity.__init__(self, device, key, spec)

    @property
    def available(self) -> bool:
        return super().available and self._src is not None

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        src = resolve_src(self.device.host, self.device.port, w.get("src"))
        if src == self._src:
            return
        self._src = src
        self._cached_image = None
        is_data = src is not None and src[:5].lower() == "data:"
        self._data = decode_data_url(src) if src and is_data else None
        if self._data is not None:
            self._attr_content_type = self._data[0]
        self._attr_image_url = None if is_data else src
        self._attr_image_last_updated = dt_util.utcnow()

    async def async_image(self) -> bytes | None:
        if self._data is not None:
            return self._data[1]
        return await super().async_image()
