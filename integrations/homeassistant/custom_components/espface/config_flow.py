"""Config flow: zeroconf discovery or manual host, PIN pairing, reauth and reconfigure."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .client import AuthStatus, HandshakeResult, TransportClosed, probe
from .client.codec import PROTOCOL_VERSION
from .const import CONF_DEVICE_ID, CONF_ENCRYPTED, CONF_NAME, CONF_PIN, CONF_TOKEN, DEFAULT_PORT, DOMAIN, FLOW_TIMEOUT
from .device import create_transport

_LOGGER = logging.getLogger(__name__)

PORT = vol.All(vol.Coerce(int), vol.Range(min=1, max=65535))
PIN_SCHEMA = vol.Schema({vol.Required(CONF_PIN): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))})


class EspFaceConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host = ""
        self._port = DEFAULT_PORT
        self._name: str | None = None
        self._lock: int | None = None
        self._encrypted = False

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
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            self._port = user_input[CONF_PORT]
            result, error = await self._probe()
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                await self.async_set_unique_id(result.hello["id"])
                self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
                self._name = result.hello.get("name")
                return await self._after_probe(result)
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT, default=DEFAULT_PORT): PORT})
        return self.async_show_form(step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors)

    # ---- PIN pairing -----------------------------------------------------------

    async def async_step_pin(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._pin_step("pin", user_input)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        self._host = entry_data[CONF_HOST]
        self._port = entry_data[CONF_PORT]
        self._name = entry_data.get(CONF_NAME)
        self._encrypted = bool(entry_data.get(CONF_ENCRYPTED))
        if self._encrypted:
            result, _ = await self._probe(token=entry_data.get(CONF_TOKEN), encrypted=True)
            if result is not None and result.status is AuthStatus.DOWNGRADE:
                return await self.async_step_reauth_downgrade()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_downgrade(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The device encrypted before and now answers in plaintext; continuing forgets that it ever encrypted."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._encrypted = False
            result, error = await self._probe()
            if result is None:
                errors["base"] = error
            elif result.status is AuthStatus.OK:
                return await self._finish(result)
            else:
                return await self.async_step_reauth_confirm()
        return self.async_show_form(step_id="reauth_downgrade", description_placeholders={"name": self._name or ""}, errors=errors)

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
            result, error = await self._probe(pin=user_input[CONF_PIN], encrypted=self._encrypted)
            if result is None:
                errors["base"] = error
            elif result.status is AuthStatus.DOWNGRADE:
                return await self._after_probe(result)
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
        errors: dict[str, str] = {}
        if user_input is not None:
            self._host = user_input[CONF_HOST].strip()
            self._port = user_input[CONF_PORT]
            self._name = entry.data.get(CONF_NAME)
            self._encrypted = bool(entry.data.get(CONF_ENCRYPTED))
            result, error = await self._probe(token=entry.data.get(CONF_TOKEN), encrypted=self._encrypted)
            if result is not None and result.status is AuthStatus.DOWNGRADE:
                return await self._after_probe(result)
            if result is None or result.hello is None:
                errors["base"] = error or "cannot_connect"
            else:
                await self.async_set_unique_id(result.hello["id"])
                self._abort_if_unique_id_mismatch()
                return await self._after_probe(result)
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT): PORT})
        values = user_input or {CONF_HOST: entry.data[CONF_HOST], CONF_PORT: entry.data[CONF_PORT]}
        return self.async_show_form(step_id="reconfigure", data_schema=self.add_suggested_values_to_schema(schema, values), errors=errors)

    # ---- helpers -------------------------------------------------------------------

    async def _probe(self, token: str | None = None, pin: str | None = None, encrypted: bool = False) -> tuple[HandshakeResult | None, str]:
        """Short-lived hello (and auth) against the device; returns the result or an error key."""
        try:
            result = await probe(
                create_transport(self.hass, self._host, self._port), token=token, pin=pin, encrypted=encrypted, timeout=FLOW_TIMEOUT
            )
        except (TransportClosed, TimeoutError, OSError) as err:
            _LOGGER.debug("cannot reach %s:%s: %s", self._host, self._port, err)
            return None, "cannot_connect"
        if result.status is AuthStatus.BUSY:
            return None, "busy"
        if result.status is AuthStatus.UNSUPPORTED:
            return None, "unsupported_version"
        return result, ""

    async def _after_probe(self, result: HandshakeResult) -> ConfigFlowResult:
        if result.status is AuthStatus.DOWNGRADE:
            if self.source == SOURCE_REAUTH:
                return await self.async_step_reauth_downgrade()
            return self.async_abort(reason="downgrade")
        if result.status is AuthStatus.OK:
            return await self._finish(result)
        if result.status is AuthStatus.LOCKED:
            self._lock = result.lock or 60
        return await self.async_step_pin()

    async def _finish(self, result: HandshakeResult) -> ConfigFlowResult:
        hello = result.hello or {}
        if self.source in (SOURCE_REAUTH, SOURCE_RECONFIGURE):
            await self.async_set_unique_id(hello.get("id"))
            self._abort_if_unique_id_mismatch()
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates={CONF_TOKEN: result.token, CONF_ENCRYPTED: result.encrypted}
            )
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            token = result.token if result.token is not None or hello.get("auth") != "pin" else entry.data.get(CONF_TOKEN)
            return self.async_update_reload_and_abort(
                entry, data_updates={CONF_HOST: self._host, CONF_PORT: self._port, CONF_TOKEN: token, CONF_ENCRYPTED: result.encrypted}
            )
        name = hello.get("name") or self._name or hello.get("id") or self._host
        return self.async_create_entry(
            title=name,
            data={
                CONF_HOST: self._host,
                CONF_PORT: self._port,
                CONF_DEVICE_ID: hello.get("id"),
                CONF_NAME: name,
                CONF_TOKEN: result.token,
                CONF_ENCRYPTED: result.encrypted,
            },
        )
