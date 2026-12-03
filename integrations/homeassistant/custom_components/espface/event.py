"""Events: toasts, dialogs, `log` widgets and the device console. History replayed on connect never fires."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, async_get_current_platform

from . import EspFaceConfigEntry
from .const import EVENT_BURST, EVENT_RATE
from .device import EspFaceDevice, dialog_attributes
from .entity import CONSOLE_KEY, DIALOG_KEY, TOAST_KEY, EntitySpec, SystemEntity, WidgetEntity


async def async_setup_entry(hass: HomeAssistant, entry: EspFaceConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    entry.runtime_data.register_platform(Platform.EVENT, async_get_current_platform(), create)


def create(device: EspFaceDevice, key: str, spec: EntitySpec) -> EventEntity:
    if key == TOAST_KEY:
        return ToastEvent(device, key, spec)
    if key == DIALOG_KEY:
        return DialogEvent(device, key, spec)
    if key == CONSOLE_KEY:
        return ConsoleEvent(device, key, spec)
    return LogEvent(device, key, spec)


class RateLimit:
    """Token bucket: `burst` at once, then `rate` per second."""

    def __init__(self, burst: int, rate: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._burst = burst
        self._rate = rate
        self._clock = clock
        self._tokens = float(burst)
        self._at = clock()

    def take(self) -> bool:
        now = self._clock()
        self._tokens = min(self._burst, self._tokens + (now - self._at) * self._rate)
        self._at = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True


class DeviceEvent(EventEntity):
    """Fires what the device sends under its key; `limited` entities drop events beyond the rate limit."""

    limited = True
    device: EspFaceDevice
    key: str

    def _setup_events(self) -> None:
        self._limit = RateLimit(EVENT_BURST, EVENT_RATE)
        self._dropped = 0

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()  # type: ignore[misc]
        self.async_on_remove(self.device.subscribe_events(self.key, self._handle_event))

    @callback
    def _handle_event(self, event_type: str, attributes: dict[str, Any]) -> None:
        if self.limited and not self._limit.take():
            self._dropped += 1
            return
        if self._dropped:
            attributes = {**attributes, "dropped": self._dropped}
            self._dropped = 0
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()


class ToastEvent(DeviceEvent, SystemEntity):
    _attr_translation_key = "notification"
    _attr_event_types = ["info", "warn", "err"]  # noqa: RUF012

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._setup_events()
        super().__init__(device, key, spec)


class DialogEvent(DeviceEvent, SystemEntity):
    limited = False
    _attr_translation_key = "dialog"
    _attr_event_types = ["confirm", "prompt", "closed"]  # noqa: RUF012

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._setup_events()
        super().__init__(device, key, spec)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Dialogs already open when the entity appears (open when Home Assistant connected) are announced now.
        for dialog in list(self.device.client.dialogs.values()):
            self._handle_event(dialog.kind, dialog_attributes(dialog))


class ConsoleEvent(DeviceEvent, SystemEntity):
    """`log` lines without widget id; disabled by default because firmware logs can be chatty."""

    _attr_translation_key = "console"
    _attr_event_types = ["line"]  # noqa: RUF012
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._setup_events()
        super().__init__(device, key, spec)


class LogEvent(DeviceEvent, WidgetEntity):
    """One `log` widget: event type `line` per live line."""

    _attr_translation_key = "log"
    _attr_event_types = ["line"]  # noqa: RUF012

    def __init__(self, device: EspFaceDevice, key: str, spec: EntitySpec) -> None:
        self._setup_events()
        super().__init__(device, key, spec)
