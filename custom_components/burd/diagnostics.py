"""Diagnostics support for the Burd parcel tracker integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import BurdConfigEntry
from .api import KNOWN_STATUS_KEYS

# Diagnostics are pasted into public issues, so redact anything that
# identifies a person, an address or a specific shipment — and the Min
# levering token, which opens the recipient's details. Spelled exactly as
# stored: the entry options, the canonical parcel and the raw dict api.py
# assembles (which never holds the recipient's details in the first place).
TO_REDACT = {
    # entry options and canonical fields we publish ourselves
    "tracking_code",
    "token",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "url",
    # raw dict
    "id",
    "number",
    "companyName",
    "orderNumber",
    "customerId",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BurdConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the Burd config entry."""
    coordinator = entry.runtime_data.coordinator
    # A status field nobody has looked at yet stays in ``raw``, and could hold
    # anything: show that it exists, not what it says.
    to_redact = TO_REDACT | {
        key
        for parcel in [*(coordinator.data or []), *(coordinator.delivered or [])]
        for status in parcel["raw"].get("statuses") or []
        for key in status
        if key not in KNOWN_STATUS_KEYS
    }

    return {
        "entry_options": async_redact_data(dict(entry.options), TO_REDACT),
        "counts": {
            "incoming_active": len(coordinator.data or []),
            "delivered": len(coordinator.delivered or []),
            "skipped_from_fetch": len(
                coordinator.delivered_codes | coordinator.final_codes
            ),
        },
        "polling": {
            "tier_minutes": coordinator.current_tier_minutes,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
            "suspended": coordinator.update_interval is None,
        },
        "incoming": async_redact_data(coordinator.data or [], to_redact),
        "delivered": async_redact_data(coordinator.delivered or [], to_redact),
    }
