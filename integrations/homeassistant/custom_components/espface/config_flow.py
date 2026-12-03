"""Config flow: zeroconf or Bluetooth discovery, manual host or Bluetooth pick, PIN pairing, reauth and reconfigure."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, ConfigEntryState, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS, CONF_HOST, CONF_PORT
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .ble import async_read_info, create_ble_transport, entry_transport, same_address, scanner_count, visible_devices
from .client import AuthStatus, HandshakeResult, Transport, TransportClosed, probe
from .client.codec import PROTOCOL_VERSION
from .const import (
    CONF_DEVICE_ID,
    CONF_NAME,
    CONF_PIN,
    CONF_TOKEN,
    CONF_TRANSPORT,
    DEFAULT_PORT,
    DOMAIN,
    FLOW_BLE_CONNECT_TIMEOUT,
    FLOW_TIMEOUT,
    TRANSPORT_BLE,
    TRANSPORT_WS,
)
from .device import create_transport

_LOGGER = logging.getLogger(__name__)

PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
PIN_SCHEMA = vol.Schema({vol.Required(CONF_PIN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))})


class EspFaceConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._transport = TRANSPORT_WS
        self._host = ""
        self._port = DEFAULT_PORT
        self._address = ""
        self._name: str | None = None
        self._lock: int | None = None

    # ---- discovery and manual entry ------------------------------------------

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        props = discovery_info.properties
        device_id = props.get("id")
        if not device_id:
            return self.async_abort(reason="invalid_discovery")
        try:
            version = int(props.get("v") or PROTOCOL_VERSION)
        except ValueError:
            return self.async_abort(reason="invalid_discovery")
        if version > PROTOCOL_VERSION:
            return self.async_abort(reason="unsupported_version")
        self._host = discovery_info.host
        self._port = discovery_info.port or DEFAULT_PORT
        self._name = props.get("name") or device_id
        await self.async_set_unique_id(device_id)
        self._abort_if_configured({CONF_HOST: self._host, CONF_PORT: self._port})
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            result, error = await self._probe()
            if result is None:
                errors["base"] = error
            elif result.hello is None or result.hello.get("id") != self.unique_id:
                return self.async_abort(reason="unique_id_mismatch")
            else:
                self._name = result.hello.get("name") or self._name
                return await self._after_probe(result)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="zeroconf_confirm", description_placeholders={"name": self._name or "", "host": self._host}, errors=errors
        )

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """The advertisement carries the service UUID and the name; the device id comes from the INFO characteristic."""
        self._transport = TRANSPORT_BLE
        self._address = discovery_info.address
        self._name = discovery_info.name or discovery_info.address
        for entry in self._async_current_entries(include_ignore=False):
            if entry_transport(entry.data) == TRANSPORT_BLE and same_address(entry.data.get(CONF_ADDRESS), self._address):
                if entry.state is ConfigEntryState.SETUP_RETRY:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="already_configured")
        info = await async_read_info(self.hass, self._address, self._name, FLOW_TIMEOUT)
        if info is not None:
            name, device_id = info
            self._name = name or self._name
            await self.async_set_unique_id(device_id)
            self._abort_if_configured({CONF_ADDRESS: self._address})
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            result, error = await self._probe()
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            elif self.unique_id is not None and result.hello.get("id") != self.unique_id:
                return self.async_abort(reason="unique_id_mismatch")
            else:
                await self.async_set_unique_id(result.hello.get("id"), raise_on_progress=False)
                self._abort_if_configured({CONF_ADDRESS: self._address})
                self._name = result.hello.get("name") or self._name
                return await self._after_probe(result)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm", description_placeholders={"name": self._name or "", "address": self._address}, errors=errors
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Network or Bluetooth; straight to the network form when Home Assistant has no connectable Bluetooth."""
        if scanner_count(self.hass) > 0:
            return self.async_show_menu(step_id="user", menu_options=["network", "ble"])
        return await self.async_step_network()

    async def async_step_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            self._port = user_input[CONF_PORT]
            result, error = await self._probe()
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                await self.async_set_unique_id(result.hello["id"])
                self._abort_if_configured({CONF_HOST: self._host, CONF_PORT: self._port})
                self._name = result.hello.get("name")
                return await self._after_probe(result)
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT, default=DEFAULT_PORT): PORT})
        return self.async_show_form(step_id="network", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    async def async_step_ble(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick one of the espFace devices Home Assistant sees over Bluetooth."""
        errors: dict[str, str] = {}
        configured = [e.data.get(CONF_ADDRESS) for e in self._async_current_entries(include_ignore=False)]
        names = {i.address: i.name for i in visible_devices(self.hass) if not any(same_address(i.address, a) for a in configured)}
        if user_input is not None:
            self._transport = TRANSPORT_BLE
            self._address = user_input[CONF_ADDRESS]
            self._name = names.get(self._address) or self._address
            result, error = await self._probe()
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                # The device is likely also a Bluetooth discovery in progress; creating the entry ends that flow.
                await self.async_set_unique_id(result.hello["id"], raise_on_progress=False)
                self._abort_if_configured({CONF_ADDRESS: self._address})
                self._name = result.hello.get("name") or self._name
                return await self._after_probe(result)
        if not names:
            return self.async_abort(reason="no_devices_found")
        schema = vol.Schema({vol.Required(CONF_ADDRESS): vol.In({a: f"{n} ({a})" for a, n in sorted(names.items(), key=lambda x: x[1])})})
        return self.async_show_form(step_id="ble", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    # ---- PIN pairing -----------------------------------------------------------

    async def async_step_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._pin_step("pin", user_input)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._load(entry_data)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._pin_step("reauth_confirm", user_input)

    async def _pin_step(self, step_id: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"name": self._name or "", "left": "", "lock": ""}
        if self._lock:
            errors["base"] = "locked"
            placeholders["lock"] = str(self._lock)
            self._lock = None
        elif user_input is not None:
            result, error = await self._probe(pin=user_input[CONF_PIN])
            if result is None:
                errors["base"] = error
            elif result.status is AuthStatus.OK:
                return await self._finish(result)
            elif result.status is AuthStatus.LOCKED:
                errors["base"] = "locked"
                placeholders["lock"] = str(result.lock or 60)
            elif result.status is AuthStatus.BAD_PIN and result.left is not None:
                errors["base"] = "invalid_pin"
                placeholders["left"] = str(result.left)
            else:
                errors["base"] = "invalid_pin_retry"
        return self.async_show_form(step_id=step_id, data_schema=PIN_SCHEMA, errors=errors, description_placeholders=placeholders)

    # ---- reconfigure -------------------------------------------------------------

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if entry_transport(entry.data) == TRANSPORT_BLE:
            return await self.async_step_reconfigure_ble(user_input)
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            self._port = user_input[CONF_PORT]
            self._name = entry.data.get(CONF_NAME)
            result, error = await self._probe(token=entry.data.get(CONF_TOKEN))
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                await self.async_set_unique_id(result.hello["id"])
                self._abort_if_unique_id_mismatch()
                return await self._after_probe(result)
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT): PORT})
        values = user_input or {CONF_HOST: entry.data[CONF_HOST], CONF_PORT: entry.data[CONF_PORT]}
        return self.async_show_form(step_id="reconfigure", data_schema=self.add_suggested_values_to_schema(schema, values), errors=errors)

    async def async_step_reconfigure_ble(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A Bluetooth entry has no host and port: pick its Bluetooth device again and re-check the pairing."""
        entry = self._get_reconfigure_entry()
        self._load(entry.data)
        current = self._address
        errors: dict[str, str] = {}
        if user_input is not None:
            self._address = user_input[CONF_ADDRESS]
            result, error = await self._probe(token=entry.data.get(CONF_TOKEN))
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                await self.async_set_unique_id(result.hello["id"])
                self._abort_if_unique_id_mismatch()
                return await self._after_probe(result)
        options = {current: f"{self._name} ({current})"}
        for info in visible_devices(self.hass):
            if not same_address(info.address, current):
                options[info.address] = f"{info.name} ({info.address})"
        schema = vol.Schema({vol.Required(CONF_ADDRESS): vol.In(options)})
        values = user_input or {CONF_ADDRESS: current}
        return self.async_show_form(
            step_id="reconfigure_ble",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            description_placeholders={"name": self._name or "", "address": current},
            errors=errors,
        )

    # ---- helpers -------------------------------------------------------------------

    def _load(self, data: Mapping[str, Any]) -> None:
        self._transport = entry_transport(data)
        self._host = data.get(CONF_HOST) or ""
        self._port = data.get(CONF_PORT) or DEFAULT_PORT
        self._address = data.get(CONF_ADDRESS) or ""
        self._name = data.get(CONF_NAME)

    def _abort_if_configured(self, updates: dict[str, Any]) -> None:
        """Abort for a known device; the stored address is only updated when the entry uses the same transport."""
        if self.unique_id is not None:
            entry = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, self.unique_id)
            if entry is not None and entry_transport(entry.data) != self._transport:
                self._abort_if_unique_id_configured()
                return
        self._abort_if_unique_id_configured(updates=updates)

    def _create_transport(self) -> Transport:
        if self._transport == TRANSPORT_BLE:
            return create_ble_transport(
                self.hass, self._address, self._name or self._address, wait=False, connect_timeout=FLOW_BLE_CONNECT_TIMEOUT
            )
        return create_transport(self.hass, self._host, self._port)

    @property
    def _endpoint(self) -> str:
        return self._address if self._transport == TRANSPORT_BLE else f"{self._host}:{self._port}"

    async def _probe(self, token: str | None = None, pin: str | None = None) -> tuple[HandshakeResult | None, str]:
        """Short-lived hello (and auth) against the device; returns the result or an error key."""
        try:
            result = await probe(self._create_transport(), token=token, pin=pin, timeout=FLOW_TIMEOUT)
        except (TransportClosed, TimeoutError, OSError) as err:
            _LOGGER.debug("cannot reach %s: %s", self._endpoint, err)
            return None, "cannot_connect"
        if result.status is AuthStatus.BUSY:
            return None, "busy"
        if result.status is AuthStatus.UNSUPPORTED:
            return None, "unsupported_version"
        return result, ""

    async def _after_probe(self, result: HandshakeResult) -> ConfigFlowResult:
        if result.status is AuthStatus.OK:
            return await self._finish(result)
        if result.status is AuthStatus.LOCKED:
            self._lock = result.lock or 60
        return await self.async_step_pin()

    async def _finish(self, result: HandshakeResult) -> ConfigFlowResult:
        hello = result.hello or {}
        ble = self._transport == TRANSPORT_BLE
        if self.source in (SOURCE_REAUTH, SOURCE_RECONFIGURE):
            await self.async_set_unique_id(hello.get("id"))
            self._abort_if_unique_id_mismatch()
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates={CONF_TOKEN: result.token})
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            token = result.token if result.token is not None or hello.get("auth") != "pin" else entry.data.get(CONF_TOKEN)
            where = {CONF_ADDRESS: self._address} if ble else {CONF_HOST: self._host, CONF_PORT: self._port}
            return self.async_update_reload_and_abort(entry, data_updates={**where, CONF_TOKEN: token})
        name = hello.get("name") or self._name or hello.get("id") or (self._address if ble else self._host)
        # WebSocket entries keep the data layout they had before Bluetooth support: no transport key.
        where = {CONF_TRANSPORT: TRANSPORT_BLE, CONF_ADDRESS: self._address} if ble else {CONF_HOST: self._host, CONF_PORT: self._port}
        return self.async_create_entry(
            title=name, data={**where, CONF_DEVICE_ID: hello.get("id"), CONF_NAME: name, CONF_TOKEN: result.token}
        )
