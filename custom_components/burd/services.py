"""Services for the Burd parcel tracker integration.

`burd.track_parcel` / `burd.untrack_parcel` let you add or remove a
tracked parcel without opening the integration options — so a Lovelace button
or an automation that reads Burd's e-mail can start tracking a parcel.
`burd.update_contents` sets or clears the text describing what is in a parcel,
tracked or not.
"""

from __future__ import annotations

import asyncio

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .config_flow import (
    InvalidTrackingInput,
    async_resolve_known,
    parcel_entry,
    parse_tracking_input,
)
from .const import CONF_CONTENTS, CONF_PARCELS, CONF_TOKEN, CONF_TRACKING_CODE, DOMAIN
from .contents import ContentsStore
from .coordinator import BurdCoordinator

SERVICE_TRACK_PARCEL = "track_parcel"
SERVICE_UNTRACK_PARCEL = "untrack_parcel"
SERVICE_UPDATE_CONTENTS = "update_contents"

_TRACK_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TRACKING_CODE): cv.string,
        vol.Optional(CONF_CONTENTS): cv.string,
    }
)
_UNTRACK_SCHEMA = vol.Schema({vol.Required(CONF_TRACKING_CODE): cv.string})
_SERVICES = {
    SERVICE_TRACK_PARCEL: _TRACK_SCHEMA,
    SERVICE_UNTRACK_PARCEL: _UNTRACK_SCHEMA,
    SERVICE_UPDATE_CONTENTS: _TRACK_SCHEMA,
}

_INPUT_ERRORS = {
    "invalid_tracking_code": "That is not a Burd shipment number or link",
    "unsupported_link": (
        "Only the Min levering link (https://k.burd.dk/f/…) and the burd.dk "
        "tracking link are supported"
    ),
    "not_recognised": "Burd does not recognise that Min levering link",
    "unknown_value": (
        "Burd knows neither a Min levering link nor a shipment number by that value"
    ),
    "token_mismatch": "That Min levering link belongs to another shipment number",
}


def _loaded_coordinator(entry: ConfigEntry) -> BurdCoordinator:
    """Return the coordinator of a set-up entry, or raise when it is not loaded."""
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError("Burd is not loaded")
    return entry.runtime_data.coordinator


async def _apply(
    call: ServiceCall, entry: ConfigEntry, code: str, token: str | None
) -> None:
    """Apply one resolved action while the entry is locked."""
    if call.service == SERVICE_UNTRACK_PARCEL:
        if entry.state is ConfigEntryState.LOADED:
            store = entry.runtime_data.coordinator.contents_store
        else:
            store = ContentsStore(call.hass, entry.entry_id)
            await store.async_load()
        await store.async_set(code, None)
    elif call.service == SERVICE_UPDATE_CONTENTS or CONF_CONTENTS in call.data:
        coordinator = _loaded_coordinator(entry)
        if await coordinator.contents_store.async_set(
            code, call.data.get(CONF_CONTENTS)
        ):
            coordinator.async_reapply_contents()
        if call.service == SERVICE_UPDATE_CONTENTS:
            return

    parcels = entry.options.get(CONF_PARCELS, [])
    updated = [p for p in parcels if p[CONF_TRACKING_CODE] != code]
    if call.service == SERVICE_TRACK_PARCEL:
        existing = next((p for p in parcels if p[CONF_TRACKING_CODE] == code), None)
        if existing is not None and (
            token is None or existing.get(CONF_TOKEN) == token
        ):
            # A call without a link never drops a saved token.
            return
        updated.append(parcel_entry(code, token))
    elif len(updated) == len(parcels):
        return
    call.hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PARCELS: updated}
    )


async def _handle(call: ServiceCall) -> None:
    """Resolve first, then serialize local changes with HA reload and removal."""
    hass = call.hass
    try:
        parsed = parse_tracking_input(call.data[CONF_TRACKING_CODE])
        entries = hass.config_entries.async_entries(DOMAIN)
        if not entries:
            raise ServiceValidationError("Burd is not set up")
        entry = entries[0]
        if call.service == SERVICE_UPDATE_CONTENTS or CONF_CONTENTS in call.data:
            _loaded_coordinator(entry)
        code, token = await async_resolve_known(
            hass, parsed, entry.options.get(CONF_PARCELS, [])
        )
    except InvalidTrackingInput as err:
        if err.reason == "cannot_connect":
            raise HomeAssistantError("Could not reach Burd, try again later") from None
        raise ServiceValidationError(_INPUT_ERRORS[err.reason]) from None

    async with entry.setup_lock:
        if hass.config_entries.async_get_entry(entry.entry_id) is not entry:
            raise ServiceValidationError("Burd is not set up")
        # A cancelled caller cannot stop an executor write. Keep HA's removal
        # lock until the local change finishes, even if the script stops.
        task = hass.async_create_task(_apply(call, entry, code, token))
        cancelled = None
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as err:
                cancelled = err
        task.result()
        if cancelled is not None:
            raise cancelled


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Burd services (idempotent)."""
    if hass.services.has_service(DOMAIN, SERVICE_TRACK_PARCEL):
        return

    for service, schema in _SERVICES.items():
        hass.services.async_register(DOMAIN, service, _handle, schema=schema)


def async_unload_services(hass: HomeAssistant) -> None:
    """Remove the Burd services (single-entry integration, so on unload)."""
    for service in _SERVICES:
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
