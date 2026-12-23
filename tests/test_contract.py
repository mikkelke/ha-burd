"""The parcel contract's checks, run over every normalised sample."""

from datetime import datetime

import pytest

from custom_components.burd.const import ParcelStatus
from custom_components.burd.parcels import normalize_parcel, parse_iso

from .payloads import ACTIVE_CODE, active_sample, delivered_sample, status

CANONICAL_KEYS = [
    "carrier",
    "barcode",
    "sender",
    "receiver",
    "contents",
    "status",
    "raw_status",
    "delivered",
    "delivered_at",
    "planned_from",
    "planned_to",
    "pickup",
    "pickup_point",
    "url",
    "weight",
    "dimensions",
    "history",
    "raw",
]


def _with_status(code: str) -> dict:
    sample = active_sample()
    sample["statuses"].append(status(code, "2026-11-18T08:00:00Z"))
    return sample


def _with_window(start: str | None, end: str | None) -> dict:
    return {**active_sample(), "timeWindow": {"start": start, "end": end}}


def _moment_only() -> dict:
    return _with_window("2026-11-18T17:00:00Z", None)


def _date_only() -> dict:
    return _with_window("2026-11-18", None)


SAMPLES = {
    "delivered": delivered_sample,
    "active": active_sample,
    "returning": lambda: _with_status("returnToSender"),
    "failed": lambda: _with_status("deliveryFailed"),
    "canceled": lambda: _with_status("canceled"),
    "moment_only": _moment_only,
    "date_only": _date_only,
    "end_only": lambda: _with_window(None, "2026-11-18T21:00:00Z"),
    "reversed": lambda: _with_window("2026-11-18T21:00:00Z", "2026-11-18T17:00:00Z"),
    "bare": lambda: {"number": ACTIVE_CODE},
}


@pytest.fixture(params=SAMPLES)
def parcel(request) -> dict:
    return normalize_parcel(SAMPLES[request.param]())


def test_keys_and_order(parcel):
    assert list(parcel) == CANONICAL_KEYS


def test_delivered_follows_status(parcel):
    assert parcel["delivered"] is (parcel["status"] is ParcelStatus.DELIVERED)


def test_delivered_at_only_when_delivered(parcel):
    if not parcel["delivered"]:
        assert parcel["delivered_at"] is None


def test_planned_window_is_ordered_and_anchored(parcel):
    if parcel["planned_to"] is not None:
        assert parcel["planned_from"] is not None
        assert parse_iso(parcel["planned_to"]) > parse_iso(parcel["planned_from"])


def test_planned_is_empty_when_the_parcel_is_done_or_waiting(parcel):
    if parcel["status"] in (
        ParcelStatus.DELIVERED,
        ParcelStatus.AT_PICKUP_POINT,
        ParcelStatus.RETURNING,
    ):
        assert parcel["planned_from"] is None
        assert parcel["planned_to"] is None


def test_burd_never_delivers_to_a_pickup_point(parcel):
    assert parcel["pickup"] is False
    assert parcel["pickup_point"] is None


def test_a_moment_ends_at_the_end_of_that_day():
    parcel = normalize_parcel(_moment_only())
    end = datetime.fromisoformat(parcel["planned_to"])
    assert (end.hour, end.minute, end.second, end.microsecond) == (23, 59, 59, 0)
    assert end.date() == parse_iso(parcel["planned_from"]).date()


def test_a_date_covers_the_whole_day():
    parcel = normalize_parcel(_date_only())
    start = datetime.fromisoformat(parcel["planned_from"])
    end = datetime.fromisoformat(parcel["planned_to"])
    assert (start.hour, start.minute, start.second) == (0, 0, 0)
    assert (end.hour, end.minute, end.second, end.microsecond) == (23, 59, 59, 0)
    assert start.date() == end.date()
