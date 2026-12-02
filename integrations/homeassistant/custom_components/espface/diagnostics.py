"""Diagnostics download: entry data with the token redacted, plus the device model."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.redact import async_redact_data

from . import EspFaceConfigEntry
from .const import CONF_TOKEN

TO_REDACT = {CONF_TOKEN, "tok"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: EspFaceConfigEntry) -> dict[str, Any]:
    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "device": async_redact_data(entry.runtime_data.diagnostics(), TO_REDACT),
    }
