"""Constants for the Burd parcel tracker integration."""

from enum import StrEnum

from homeassistant.const import Platform

DOMAIN = "burd"


class ParcelStatus(StrEnum):
    """Carrier-agnostic parcel status.

    **Do not extend or rename these members.** Every integration in the parcel
    suite publishes exactly this vocabulary on the ``status`` field of each
    normalised parcel, so cross-carrier automations and the aggregator can
    target ``status: out_for_delivery`` regardless of carrier. Listed in
    roughly the order a parcel moves through.
    """

    REGISTERED = "registered"  # Sender announced the parcel; not handed over yet
    IN_TRANSIT = "in_transit"  # In the carrier's network
    OUT_FOR_DELIVERY = "out_for_delivery"  # On a delivery vehicle today
    AT_PICKUP_POINT = "at_pickup_point"  # Ready to collect at a pickup location
    DELIVERED = "delivered"  # Handed over
    RETURNING = "returning"  # Failed delivery, going back to sender
    PROBLEM = "problem"  # Carrier reports an exception/issue
    UNKNOWN = "unknown"  # Raw status we have not mapped yet


PLATFORMS = [Platform.BUTTON, Platform.CALENDAR, Platform.SENSOR]

# Every optional key the parcel contract defines. CAPABILITIES below must be a
# subset of this — it exists so a typo in CAPABILITIES fails a test instead of
# silently dropping a carrier off a table on the docs site.
KNOWN_CAPABILITIES = frozenset(
    {
        "weight",
        "dimensions",
        "delivery_window",
        "pickup_point",
        "url",
        "history",
        "contents",
    }
)

# Every value not listed here comes back as a literal ``None`` from
# normalize_parcel() in parcels.py. The docs site's carrier comparison table is
# generated straight from this constant.
#
#   "weight"            never: Burd does not publish a weight
#   "dimensions"        never: Burd does not publish dimensions
#   "delivery_window"   pending: only with a Min levering link, see below
#   "pickup_point"      never: Burd delivers to the door only
#   "url"               the burd.dk tracking page for the number
#   "history"           the status list arrives in the same response
#   "contents"          never: only the user's own text fills it
CAPABILITIES = frozenset({"url", "history"})

# Fields whose support is not confirmed yet — typically a carrier built without
# a real parcel to check against. Leave this empty once the open questions are
# answered. A field is in exactly one of three states: in CAPABILITIES (seen
# populated), in PENDING_CAPABILITIES (docs site shows "awaiting data"), or in
# neither (the API never exposes it). Pending fields must still come back as a
# literal ``None`` from normalize_parcel() until they are confirmed and moved
# into CAPABILITIES. A multi-backend carrier declares
# PENDING_CAPABILITIES_BY_VARIANT with the same keys as its
# CAPABILITIES_BY_VARIANT instead (omit backends with nothing pending).
PENDING_CAPABILITIES: frozenset[str] = frozenset({"delivery_window"})

# If this carrier ever grows a second backend with a genuinely different
# payload shape (a country-specific API, not just a config option), replace
# the single CAPABILITIES above with a CAPABILITIES_BY_VARIANT dict instead:
#
#   CAPABILITIES_BY_VARIANT = {
#       "Germany": frozenset({"pickup_point", "url", "history"}),
#       "Other": frozenset({"weight", "dimensions", "delivery_window",
#                            "pickup_point", "url", "history"}),
#   }
#
# Key order is display order on the docs site's comparison table; label each
# key exactly as the carrier's own country/backend selector does. The docs
# site's generator accepts either shape — don't declare both. Do not add this
# preemptively: a single-backend carrier (the common case) keeps the flat
# CAPABILITIES above.

# Public, unauthenticated endpoints, the same ones burd.dk/track and the
# recipient's "Min levering" page call. The status list is keyed on the
# 18-digit shipment number and answers HTTP 400 with an empty body for a
# number Burd does not know (yet). The labels are Burd's own text per status
# type, per webshop and language. The Min levering endpoint is keyed on the
# token from the recipient's link; it also returns the recipient's name,
# address and contact details, which api.py drops before anything else sees
# the reply. An unknown or expired token answers 200 without a barcode.
STATUS_API_URL = (
    "https://burdorderstatusapiprod.azurewebsites.net/api/TrackAndTraceStatuses"
)
LABELS_API_URL = (
    "https://burdorderstatusapiprod.azurewebsites.net"
    "/api/TrackAndTraceStatuses/Descriptions"
)
TOKEN_API_URL = (
    "https://burduirescheduleapiprod.azurewebsites.net"
    "/v1/Rescheduling/UIReschedulingInfo/{token}"
)
TRACKING_URL = "https://burd.dk/track?code={tracking_code}"
MY_DELIVERY_URL = "https://k.burd.dk/f/{token}"

# Tracked parcels live in the config entry options as a list of
# ``{tracking_code, token?}`` dicts. ``tracking_code`` is always the shipment
# number; ``token`` is the Min levering token when the user pasted that link.
# The token opens the recipient's personal details, so it never leaves the
# entry options: not in ``raw``, attributes, events, logs or diagnostics.
CONF_PARCELS = "parcels"
CONF_TRACKING_CODE = "tracking_code"
CONF_TOKEN = "token"
CONF_CONTENTS = "contents"

# Delivered-parcels retention: keep delivered parcels visible for the last N
# days, or keep only the N most recent — identical across the suite.
CONF_DELIVERED_FILTER_TYPE = "delivered_filter_type"
CONF_DELIVERED_FILTER_AMOUNT = "delivered_filter_amount"
DEFAULT_DELIVERED_FILTER_TYPE = "days"
DEFAULT_DELIVERED_FILTER_AMOUNT = 7

# Dynamic, status-driven polling — unconditional across the suite, no
# user-facing interval option (see CLAUDE.md's "Dynamic polling"
# section for the full algorithm and the reasoning behind it).
#
# Quiet window: no polling between these local hours except the two anchors
# below, for overnight / end-of-day catch-up.
QUIET_WINDOW_START_HOUR = 0
QUIET_WINDOW_END_HOUR = 6

# Cadence while polling is active (minutes). Hot = at least one tracked,
# not-yet-delivered parcel is out_for_delivery within HOT_LOOKAHEAD_HOURS of
# its planned_from (or has no planned_from at all); mid = anything else still
# in flight (registered, in_transit, at_pickup_point, unknown, problem,
# returning).
HOT_INTERVAL_MINUTES = 15
MID_INTERVAL_MINUTES = 45
HOT_LOOKAHEAD_HOURS = 1

# A cancelled or returned shipment is final at Burd, but the status can still
# be corrected shortly after. It keeps polling this long after that status was
# set, then it is skipped from the fetch like a delivered one.
FINAL_GRACE_HOURS = 24
# Burd answers a quick run of lookups with a 429 that carries no Retry-After,
# so a cycle's parcels go one at a time, this far apart, instead of together.
# A cycle is allowed to take parcel_count * this instead.
REQUEST_SPACING_SECONDS = 3.0


# Small, stable per-install offset added to every computed interval so
# different installs don't all hit an anchor or tier boundary at the same
# second. Deterministic (hash of the config entry id), not random.
STAGGER_MINUTES = 7

# Per-parcel status history is opt-in and off by default, identical across the
# suite. Keep it off by default even when — as here — the timeline arrives in
# the same response and costs no extra request: it is a large attribute, and on
# carriers that need a second call per parcel the cost is real.
CONF_INCLUDE_HISTORY = "include_history"
DEFAULT_INCLUDE_HISTORY = False

# Cap each parcel's history to the most recent N events so the attribute stays
# well under HA's ~16 KB state-attribute limit.
HISTORY_MAX_EVENTS = 20
