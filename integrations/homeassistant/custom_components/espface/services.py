"""Action espface.answer_dialog: the only way the integration answers a device dialog."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .const import ATTR_DIALOG_ID, ATTR_OK, ATTR_VALUE, DOMAIN, SERVICE_ANSWER_DIALOG

if TYPE_CHECKING:
    from .device import EspFaceDevice

ANSWER_DIALOG_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Required(ATTR_OK): cv.boolean,
        vol.Optional(ATTR_VALUE): cv.string,
        vol.Optional(ATTR_DIALOG_ID): cv.string,
    }
)


def _device(hass: HomeAssistant, device_id: str) -> EspFaceDevice:
    entry_ids = dev.config_entries if (dev := dr.async_get(hass).async_get(device_id)) else set()
    entries = [e for i in entry_ids if (e := hass.config_entries.async_get_entry(i)) and e.domain == DOMAIN]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="invalid_device", translation_placeholders={"device_id": device_id}
        )
    entry = entries[0]
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="device_offline", translation_placeholders={"name": entry.title, "dialog_id": ""}
        )
    return entry.runtime_data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def answer_dialog(call: ServiceCall) -> None:
        device = _device(hass, call.data[ATTR_DEVICE_ID])
        await device.async_answer_dialog(call.data[ATTR_OK], call.data.get(ATTR_VALUE), call.data.get(ATTR_DIALOG_ID) or None)

    hass.services.async_register(DOMAIN, SERVICE_ANSWER_DIALOG, answer_dialog, schema=ANSWER_DIALOG_SCHEMA)
