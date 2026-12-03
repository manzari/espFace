"""Runtime object of one config entry: the client session, entity bookkeeping and device registry."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_ADDRESS, CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import EntityPlatform
from homeassistant.util import dt as dt_util

from .ble import HaBleLink, create_ble_transport, entry_transport
from .client import (
    BleTransport,
    ClientListener,
    ClientState,
    Dialog,
    EspFaceClient,
    HandshakeResult,
    MessageTooLarge,
    NoDialog,
    NotConnected,
    OtaState,
    Transport,
    TransportClosed,
    WsTransport,
    valid_repo,
    ws_url,
)
from .const import BLE_SETUP_TIMEOUT, CONF_DEVICE_ID, CONF_TOKEN, DOMAIN, MANUFACTURER, SETUP_TIMEOUT, TRANSPORT_BLE
from .entity import CONSOLE_KEY, DIALOG_KEY, FIRMWARE_KEY, SYS_KEY, SYSTEM_KEYS, SYSTEM_SPECS, TOAST_KEY, EntitySpec, widget_specs

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)

DOCS_URL = "https://espface.manzari.dev/docs/guide/home-assistant"

type EntityFactory = Callable[[EspFaceDevice, str, EntitySpec], Entity]
type EventListener = Callable[[str, dict[str, Any]], None]


def points_key(chart_id: str, series_id: str) -> str:
    """Listener key for new points of one chart series; widget keys never contain ':'."""
    return f"pts:{chart_id}-{series_id}"


def dialog_attributes(dialog: Dialog) -> dict[str, Any]:
    return {
        "dialog_id": dialog.id,
        "title": dialog.title,
        "message": dialog.message,
        "default": dialog.default,
        "timeout": dialog.timeout,
    }


def ha_clock() -> tuple[int, int]:
    """Unix seconds and the offset of HA's configured time zone in minutes east of UTC."""
    offset = dt_util.now().utcoffset()
    return int(time.time()), int(offset.total_seconds() // 60) if offset else 0


def create_transport(hass: HomeAssistant, host: str, port: int) -> Transport:
    return WsTransport(async_get_clientsession(hass), ws_url(host, port))


def issue_id(device_id: str) -> str:
    return f"old_firmware_{device_id}"


class EspFaceDevice(ClientListener):
    """Feeds entities from one EspFaceClient and keeps the entity set in line with the device UI."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.transport_kind = entry_transport(entry.data)
        # WebSocket entries have host and port, Bluetooth entries an address.
        self.host: str | None = entry.data.get(CONF_HOST)
        self.port: int | None = entry.data.get(CONF_PORT)
        self.address: str | None = entry.data.get(CONF_ADDRESS)
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self.client = EspFaceClient(
            self._create_transport,
            token=entry.data.get(CONF_TOKEN),
            listener=self,
            clock=ha_clock,
        )
        self._listeners: dict[str, set[Callable[[], None]]] = defaultdict(set)
        self._event_listeners: dict[str, set[EventListener]] = defaultdict(set)
        self._platforms: dict[Platform, tuple[EntityPlatform, EntityFactory]] = {}
        self._entities: dict[str, tuple[EntitySpec, Entity]] = {}
        self._sync_lock = asyncio.Lock()
        self._first_ui = asyncio.Event()
        self._auth_failed = asyncio.Event()
        self._running = False
        self._registry_info: tuple[Any, ...] | None = None

    # ---- lifecycle --------------------------------------------------------

    @property
    def is_ble(self) -> bool:
        return self.transport_kind == TRANSPORT_BLE

    @property
    def endpoint(self) -> str:
        return str(self.address) if self.is_ble else f"{self.host}:{self.port}"

    def _create_transport(self) -> Transport:
        if self.is_ble:
            return create_ble_transport(self.hass, str(self.address), self.entry.title)
        return create_transport(self.hass, str(self.host), int(self.port or 0))

    async def async_start(self) -> None:
        """Start the session and wait for the first `ui`; raises for HA to retry or reauthenticate."""
        if self.is_ble and not HaBleLink(self.hass, str(self.address), self.entry.title).present():
            # Bluetooth discovery of this address reloads the entry once it advertises again (config_flow).
            raise ConfigEntryNotReady(f"{self.address} is not in range of a connectable Bluetooth adapter or proxy")
        timeout = BLE_SETUP_TIMEOUT if self.is_ble else SETUP_TIMEOUT
        self.entry.async_create_background_task(self.hass, self.client.run(), f"espface {self.device_id}")
        first_ui = asyncio.ensure_future(self._first_ui.wait())
        auth_failed = asyncio.ensure_future(self._auth_failed.wait())
        try:
            done, _ = await asyncio.wait({first_ui, auth_failed}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            first_ui.cancel()
            auth_failed.cancel()
        if auth_failed in done:
            await self.client.stop()
            raise ConfigEntryAuthFailed("the device rejected the stored token")
        if first_ui not in done:
            await self.client.stop()
            raise ConfigEntryNotReady(f"no UI from {self.endpoint} within {timeout:.0f} s")
        self._update_registry()

    @callback
    def async_mark_running(self) -> None:
        self._running = True

    async def async_stop(self) -> None:
        self._running = False
        await self.client.stop()

    @property
    def connected(self) -> bool:
        return self.client.connected

    @property
    def name(self) -> str:
        return self.client.device.name or self.entry.title

    def unique_id(self, key: str) -> str:
        return f"{self.device_id}_{key}"

    # ---- commands (no optimistic state: the device echoes accepted values in `upd`) ----

    async def async_set(self, widget_id: str, value: Any) -> None:
        await self._send(self.client.set(widget_id, value))

    async def async_ev(self, widget_id: str, value: int | None = None) -> None:
        await self._send(self.client.ev(widget_id, value))

    async def async_sys(self, cmd: str) -> None:
        await self._send(self.client.sys(cmd))

    async def async_ota_url(self, url: str) -> OtaState:
        """`sys ota.url` and wait for the device's result."""
        return await self._send(self.client.ota_url(url))

    async def async_answer_dialog(self, ok: bool, value: str | None, dialog_id: str | None) -> None:
        """The only place that answers a dialog: the espface.answer_dialog action."""
        placeholders = {"name": self.name, "dialog_id": dialog_id or ""}
        if not self.connected:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="device_offline", translation_placeholders=placeholders)
        try:
            await self._send(self.client.answer_dialog(ok, value, dialog_id))
        except NoDialog as err:
            key = "unknown_dialog" if dialog_id else "no_dialog"
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders) from err

    async def _send[T](self, coro: Coroutine[Any, Any, T]) -> T:
        try:
            return await coro
        except MessageTooLarge as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="too_large") from err
        except (NotConnected, TransportClosed) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected", translation_placeholders={"name": self.name}
            ) from err

    # ---- entity bookkeeping -------------------------------------------------

    @callback
    def register_platform(self, domain: Platform, platform: EntityPlatform, factory: EntityFactory) -> None:
        self._platforms[domain] = (platform, factory)

    @callback
    def subscribe(self, key: str, fn: Callable[[], None]) -> Callable[[], None]:
        self._listeners[key].add(fn)
        return lambda: self._listeners[key].discard(fn)

    @callback
    def subscribe_events(self, key: str, fn: EventListener) -> Callable[[], None]:
        self._event_listeners[key].add(fn)
        return lambda: self._event_listeners[key].discard(fn)

    def system_specs(self) -> dict[str, EntitySpec]:
        dev = self.client.device
        out = {key: spec for key, (spec, cap) in SYSTEM_SPECS.items() if cap is None or dev.has_cap(cap)}
        if dev.has_cap("info") and valid_repo(dev.info.get("repo")):
            out[FIRMWARE_KEY] = EntitySpec(Platform.UPDATE, FIRMWARE_KEY, category="config" if dev.has_cap("otaurl") else "diag")
        return out

    def widget_specs(self, wid: str) -> dict[str, EntitySpec]:
        w = self.client.model.widgets.get(wid)
        if w is None or "-" in wid:
            return {}
        out = {}
        for key, spec in widget_specs(wid, w).items():
            if key in SYSTEM_KEYS:
                _LOGGER.debug("%s: entity key %s is reserved for a system entity, skipped", wid, key)
                continue
            out[key] = spec
        return out

    def desired_specs(self) -> dict[str, EntitySpec]:
        out = self.system_specs()
        for wid in self.client.model.widgets:
            for key, spec in self.widget_specs(wid).items():
                out.setdefault(key, spec)
        return out

    async def async_sync_entities(self) -> None:
        """Diff the entity set against the current UI: add new widgets, remove gone or retyped ones, re-add changed hints."""
        if not self.client.model.received_ui:
            return
        async with self._sync_lock:
            desired = self.desired_specs()
            for key, (spec, entity) in list(self._entities.items()):
                want = desired.get(key)
                if want != spec:
                    del self._entities[key]
                    # Same platform and kind: only the hint changed, so the registry entry (and user settings) stays.
                    retyped = want is None or (want.platform, want.kind) != (spec.platform, spec.kind)
                    await self._remove_entity(key, spec, entity, keep_registry=not retyped)
            ent_reg = er.async_get(self.hass)
            wanted = {(spec.platform.value, self.unique_id(key)) for key, spec in desired.items()}
            for reg in er.async_entries_for_config_entry(ent_reg, self.entry.entry_id):
                if (reg.domain, reg.unique_id) not in wanted:
                    ent_reg.async_remove(reg.entity_id)
            new: dict[Platform, list[Entity]] = defaultdict(list)
            for key, spec in desired.items():
                if key in self._entities or spec.platform not in self._platforms:
                    continue
                entity = self._platforms[spec.platform][1](self, key, spec)
                self._entities[key] = (spec, entity)
                new[spec.platform].append(entity)
            for domain, entities in new.items():
                await self._platforms[domain][0].async_add_entities(entities)

    async def _remove_entity(self, key: str, spec: EntitySpec, entity: Entity, keep_registry: bool = False) -> None:
        if entity.hass is not None and entity.platform is not None:
            await entity.async_remove(force_remove=True)
        if keep_registry:
            return
        ent_reg = er.async_get(self.hass)
        if entity_id := ent_reg.async_get_entity_id(spec.platform, DOMAIN, self.unique_id(key)):
            ent_reg.async_remove(entity_id)

    def _schedule_sync(self) -> None:
        if self._running:
            self.entry.async_create_task(self.hass, self.async_sync_entities(), f"espface sync {self.device_id}")

    def _notify(self, key: str) -> None:
        for fn in list(self._listeners.get(key, ())):
            fn()

    def _notify_all(self) -> None:
        for key in list(self._listeners):
            self._notify(key)

    def _fire(self, key: str, event_type: str, attributes: dict[str, Any]) -> None:
        for fn in list(self._event_listeners.get(key, ())):
            fn(event_type, attributes)

    def _owned_specs(self, wid: str) -> dict[str, EntitySpec]:
        return {k: s for k, (s, _) in self._entities.items() if k not in SYSTEM_KEYS and k.partition("-")[0] == wid}

    # ---- client callbacks ---------------------------------------------------

    def on_state(self, state: ClientState) -> None:
        self._notify_all()

    def on_hello(self, hello: dict[str, Any]) -> None:
        if self._running:
            self._update_registry()

    def on_ui(self) -> None:
        self._first_ui.set()
        self._update_issue()
        self._schedule_sync()
        self._notify_all()

    def on_values(self, ids: list[str]) -> None:
        for wid in ids:
            self._notify(wid)

    def on_prop(self, widget_id: str) -> None:
        if self.widget_specs(widget_id) != self._owned_specs(widget_id):
            self._schedule_sync()
        self._notify(widget_id)

    def on_info(self) -> None:
        self._update_registry()
        have = {k: s for k, (s, _) in self._entities.items() if k in SYSTEM_KEYS}
        if self.system_specs() != have:
            self._schedule_sync()
        self._notify(SYS_KEY)

    def on_points(self, chart_id: str, series_id: str) -> None:
        self._notify(points_key(chart_id, series_id))

    def on_toast(self, level: str, message: str) -> None:
        self._fire(TOAST_KEY, level, {"message": message})

    def on_log(self, log_id: str | None, message: str, color: str | None) -> None:
        self._fire(CONSOLE_KEY if log_id is None else log_id, "line", {"message": message, "color": color})

    def on_dialog(self, dialog: Dialog) -> None:
        self._fire(DIALOG_KEY, dialog.kind, dialog_attributes(dialog))

    def on_dialog_closed(self, dialog: Dialog) -> None:
        self._fire(DIALOG_KEY, "closed", dialog_attributes(dialog))

    def on_ota(self, ota: OtaState | None) -> None:
        self._notify(FIRMWARE_KEY)

    def on_page_all(self, supported: bool) -> None:
        self._update_issue()

    def on_auth_failed(self, result: HandshakeResult) -> None:
        self._auth_failed.set()
        if self._running:
            _LOGGER.warning("%s rejected the stored token, starting reauthentication", self.name)
            self.entry.async_start_reauth(self.hass)

    # ---- registries -----------------------------------------------------------

    def _update_issue(self) -> None:
        page_all = self.client.page_all
        if page_all is None:
            return
        if page_all is False and self.client.model.page_count() > 1:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id(self.device_id),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="old_firmware",
                translation_placeholders={"name": self.name},
                learn_more_url=DOCS_URL,
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id(self.device_id))

    def _update_registry(self) -> None:
        dev = self.client.device
        info = dev.info if dev.has_cap("info") else {}
        chip, mac = info.get("chip"), info.get("mac")
        key = (dev.name, dev.hello.get("fw"), chip, mac, self.host, self.port, self.address)
        if key == self._registry_info:
            return
        self._registry_info = key
        extra: dict[str, Any] = {}
        connections: set[tuple[str, str]] = set()
        if isinstance(chip, str) and chip:
            extra["model"] = chip
        if isinstance(mac, str) and mac:
            connections.add((dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac)))
        if self.is_ble:
            # No web page to link: the device may have no network at all.
            connections.add((dr.CONNECTION_BLUETOOTH, str(self.address).upper()))
        else:
            extra["configuration_url"] = f"http://{self.host}:{self.port}/"
        if connections:
            extra["connections"] = connections
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, self.device_id)},
            manufacturer=MANUFACTURER,
            name=dev.name or self.entry.title,
            sw_version=dev.hello.get("fw"),
            **extra,
        )

    def diagnostics(self) -> dict[str, Any]:
        secret = {wid for wid, w in self.client.model.widgets.items() if w.get("secret")}
        transport = self.client.transport
        return {
            "transport": self.transport_kind,
            "ble": transport.describe() if isinstance(transport, BleTransport) else None,
            "state": self.client.state,
            "page_all": self.client.page_all,
            "sessions": self.client.sessions,
            "hello": self.client.device.hello,
            "info": self.client.device.info,
            "rev": self.client.model.rev,
            "widgets": list(self.client.model.widgets.values()),
            "values": {k: ("**REDACTED**" if k in secret else v) for k, v in self.client.model.values.items()},
            "charts": self.client.model.charts,
            "dialogs": [dialog_attributes(d) | {"kind": d.kind} for d in self.client.dialogs.values()],
            "ota": asdict(self.client.ota) if self.client.ota else None,
            "entities": {key: [spec.platform.value, spec.kind] for key, (spec, _) in self._entities.items()},
        }
