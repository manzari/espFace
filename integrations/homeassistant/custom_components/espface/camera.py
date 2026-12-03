"""Cameras: `stream` widgets (MJPEG). `src` resolves like the web renderer; stills come from the stream."""

from __future__ import annotations

import asyncio
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.components.camera import Camera
from homeassistant.components.mjpeg.camera import async_extract_image_from_mjpeg
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_aiohttp_proxy_web, async_get_clientsession
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .client import resolve_src
from .const import DOMAIN
from .device import EspFaceDevice
from .entity import EntitySpec, WidgetEntity

TIMEOUT_S = 10
BUFFER_SIZE = 102400


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.CAMERA, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> Camera:
    return StreamCamera(device, key, spec)


class StreamCamera(WidgetEntity, Camera):
    """Proxies the MJPEG stream; a still is the first frame of the stream (Home Assistant's mjpeg helper)."""

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        Camera.__init__(self)
        self.stream_url: str | None = None
        WidgetEntity.__init__(self, device, key, spec)

    @property
    def available(self) -> bool:
        return super().available and self.stream_url is not None

    def _refresh_widget(self, w: dict[str, Any], value: Any) -> None:
        src = resolve_src(self.device.host, self.device.port, w.get("src"))
        self.stream_url = src if src and src[:5].lower() != "data:" else None

    async def async_camera_image(self, width: int | None = None, height: int | None = None) -> bytes | None:
        if (url := self.stream_url) is None:
            return None
        try:
            async with asyncio.timeout(TIMEOUT_S), async_get_clientsession(self.hass).get(url) as resp:
                resp.raise_for_status()
                return await async_extract_image_from_mjpeg(resp.content.iter_chunked(BUFFER_SIZE))
        except (TimeoutError, aiohttp.ClientError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="stream_failed", translation_placeholders={"name": str(self.name)}
            ) from err

    async def handle_async_mjpeg_stream(self, request: web.Request) -> web.StreamResponse | None:
        if (url := self.stream_url) is None:
            return None
        return await async_aiohttp_proxy_web(self.hass, request, async_get_clientsession(self.hass).get(url))
