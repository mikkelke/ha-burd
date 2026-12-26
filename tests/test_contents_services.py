"""Tests for the contents action, the track_parcel field and the store lifecycle."""

import asyncio
from datetime import timedelta
import threading
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er, storage
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component import common
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.burd import parcels as parcels_module
from custom_components.burd.const import (
    CONF_DELIVERED_FILTER_AMOUNT,
    CONF_DELIVERED_FILTER_TYPE,
    CONF_PARCELS,
    CONF_TOKEN,
    CONF_TRACKING_CODE,
    DOMAIN,
)
from custom_components.burd.coordinator import BurdCoordinator

from .payloads import (
    ACTIVE_CODE,
    DELIVERED_CODE,
    TOKEN,
    active_sample,
    delivered_sample,
)

CLIENT = "custom_components.burd.api.BurdApiClient"
REFRESH = f"{BurdCoordinator.__module__}.BurdCoordinator"
UNTRACKED = "100000000000000555"
COORDINATOR = BurdCoordinator.__module__
STORE_KEY = f"{DOMAIN}.contents.%s"


def _config_entry(parcels: list[dict]) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, options={CONF_PARCELS: parcels}
    )


async def _setup(hass, codes: list[str] | None = None) -> MockConfigEntry:
    entry = _config_entry([{CONF_TRACKING_CODE: code} for code in codes or []])
    entry.add_to_hass(hass)
    with patch(
        f"{CLIENT}.async_get_parcel", new=AsyncMock(return_value=active_sample())
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _call(hass, service: str, data: dict) -> None:
    with patch(
        f"{CLIENT}.async_get_parcel",
        new=AsyncMock(side_effect=lambda code, token=None: active_sample(code)),
    ):
        await hass.services.async_call(DOMAIN, service, data, blocking=True)
        await hass.async_block_till_done()
        # A refresh requested inside the debouncer's cooldown runs after it.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()


def _contents(entry: MockConfigEntry, code: str) -> str | None:
    parcels = {p["barcode"]: p for p in entry.runtime_data.coordinator.data}
    return parcels[code]["contents"]


async def test_a_parcel_has_no_contents_without_a_stored_value(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    assert _contents(entry, ACTIVE_CODE) is None


async def test_update_contents_sets_replaces_and_clears(hass):
    entry = await _setup(hass, [ACTIVE_CODE])

    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": " Running  shoes "},
    )
    assert _contents(entry, ACTIVE_CODE) == "Running shoes"

    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Winter socks"},
    )
    assert _contents(entry, ACTIVE_CODE) == "Winter socks"

    await _call(
        hass, "update_contents", {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "  "}
    )
    assert _contents(entry, ACTIVE_CODE) is None


async def test_update_contents_without_text_clears(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
    )

    await _call(hass, "update_contents", {CONF_TRACKING_CODE: ACTIVE_CODE})

    assert _contents(entry, ACTIVE_CODE) is None


async def test_update_contents_normalizes_the_code(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: "1000 0000-0000 000001", "contents": "Running shoes"},
    )
    assert _contents(entry, ACTIVE_CODE) == "Running shoes"


async def test_update_contents_works_for_a_code_that_is_not_tracked(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: UNTRACKED, "contents": "Running shoes"},
    )

    assert entry.runtime_data.coordinator.contents_store.get(UNTRACKED) == (
        "Running shoes"
    )
    assert entry.options[CONF_PARCELS] == [{CONF_TRACKING_CODE: ACTIVE_CODE}]


async def test_update_contents_requests_no_refresh(hass):
    await _setup(hass, [ACTIVE_CODE])
    data = {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"}
    with (
        patch(f"{REFRESH}.async_request_refresh", new=AsyncMock()) as refresh,
        patch(f"{CLIENT}.async_get_parcel", new=AsyncMock()) as fetch,
    ):
        await hass.services.async_call(DOMAIN, "update_contents", data, blocking=True)
        await hass.services.async_call(DOMAIN, "update_contents", data, blocking=True)
        await hass.services.async_call(
            DOMAIN, "update_contents", {CONF_TRACKING_CODE: UNTRACKED}, blocking=True
        )
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()
    refresh.assert_not_called()
    fetch.assert_not_called()


async def test_listeners_fire_once_per_real_change(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    coordinator = entry.runtime_data.coordinator
    data = {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"}
    with patch.object(
        coordinator, "async_update_listeners", wraps=coordinator.async_update_listeners
    ) as listeners:
        await hass.services.async_call(DOMAIN, "update_contents", data, blocking=True)
        assert listeners.call_count == 1
        await hass.services.async_call(DOMAIN, "update_contents", data, blocking=True)
        assert listeners.call_count == 1
        await hass.services.async_call(
            DOMAIN, "update_contents", {CONF_TRACKING_CODE: UNTRACKED}, blocking=True
        )
        assert listeners.call_count == 1
        await hass.services.async_call(
            DOMAIN, "update_contents", {CONF_TRACKING_CODE: ACTIVE_CODE}, blocking=True
        )
        assert listeners.call_count == 2


async def test_update_contents_rejects_an_empty_code(hass):
    await _setup(hass)
    with pytest.raises(ServiceValidationError):
        await _call(hass, "update_contents", {CONF_TRACKING_CODE: ""})


@pytest.mark.parametrize("service", ["track_parcel", "update_contents"])
async def test_setting_contents_needs_a_loaded_entry_before_lookup(hass, service):
    entry = await _setup(hass)
    entry.mock_state(hass, ConfigEntryState.SETUP_RETRY)
    with (
        patch(f"{CLIENT}.async_resolve_token") as resolve,
        pytest.raises(ServiceValidationError, match="not loaded"),
    ):
        await _call(
            hass, service, {CONF_TRACKING_CODE: TOKEN, "contents": "Running shoes"}
        )
    resolve.assert_not_called()


async def test_track_parcel_stores_contents_for_a_new_code(hass):
    entry = await _setup(hass)
    await _call(
        hass,
        "track_parcel",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
    )

    assert entry.options[CONF_PARCELS] == [{CONF_TRACKING_CODE: ACTIVE_CODE}]
    assert _contents(entry, ACTIVE_CODE) == "Running shoes"


async def test_track_parcel_without_contents_is_unchanged(hass):
    entry = await _setup(hass)
    await _call(hass, "track_parcel", {CONF_TRACKING_CODE: ACTIVE_CODE})

    assert entry.runtime_data.coordinator.contents_store.get(ACTIVE_CODE) is None
    assert _contents(entry, ACTIVE_CODE) is None


async def test_track_parcel_replaces_and_clears_contents_of_a_tracked_code(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    track = {CONF_TRACKING_CODE: ACTIVE_CODE}

    await _call(hass, "track_parcel", {**track, "contents": "Running shoes"})
    assert _contents(entry, ACTIVE_CODE) == "Running shoes"

    await _call(hass, "track_parcel", {**track, "contents": "Winter socks"})
    assert _contents(entry, ACTIVE_CODE) == "Winter socks"

    await _call(hass, "track_parcel", {**track, "contents": ""})
    assert _contents(entry, ACTIVE_CODE) is None
    assert entry.options[CONF_PARCELS] == [{CONF_TRACKING_CODE: ACTIVE_CODE}]


async def test_track_parcel_contents_change_of_a_tracked_code_requests_no_refresh(
    hass,
):
    entry = await _setup(hass, [ACTIVE_CODE])
    coordinator = entry.runtime_data.coordinator
    data = {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"}
    with (
        patch(f"{REFRESH}.async_request_refresh", new=AsyncMock()) as refresh,
        patch(f"{CLIENT}.async_get_parcel", new=AsyncMock()) as fetch,
        patch.object(
            coordinator,
            "async_update_listeners",
            wraps=coordinator.async_update_listeners,
        ) as listeners,
    ):
        await hass.services.async_call(DOMAIN, "track_parcel", data, blocking=True)
        await hass.services.async_call(DOMAIN, "track_parcel", data, blocking=True)
        await hass.async_block_till_done()
    refresh.assert_not_called()
    fetch.assert_not_called()
    assert listeners.call_count == 1
    assert _contents(entry, ACTIVE_CODE) == "Running shoes"


async def test_untrack_parcel_drops_the_contents(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
    )

    await _call(hass, "untrack_parcel", {CONF_TRACKING_CODE: ACTIVE_CODE})

    assert entry.runtime_data.coordinator.contents_store.get(ACTIVE_CODE) is None
    assert entry.options[CONF_PARCELS] == []


async def _update_without_time_skip(hass):
    await hass.services.async_call(
        DOMAIN,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
        blocking=True,
    )


async def test_untrack_while_not_loaded_forgets_the_contents(hass, hass_storage):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _update_without_time_skip(hass)
    key = STORE_KEY % entry.entry_id

    entry.mock_state(hass, ConfigEntryState.SETUP_RETRY)
    await hass.services.async_call(
        DOMAIN, "untrack_parcel", {CONF_TRACKING_CODE: ACTIVE_CODE}, blocking=True
    )
    assert entry.options[CONF_PARCELS] == []
    assert "Running shoes" not in str(hass_storage[key])

    entry.mock_state(hass, ConfigEntryState.LOADED)
    assert await hass.config_entries.async_unload(entry.entry_id)
    with patch(
        f"{CLIENT}.async_get_parcel", new=AsyncMock(return_value=active_sample())
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    await _call(hass, "track_parcel", {CONF_TRACKING_CODE: ACTIVE_CODE})
    assert _contents(entry, ACTIVE_CODE) is None


async def test_a_stored_value_survives_a_restart_of_the_entry(hass):
    entry = await _setup(hass, [ACTIVE_CODE])
    await _update_without_time_skip(hass)
    with patch(
        f"{CLIENT}.async_get_parcel", new=AsyncMock(return_value=active_sample())
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert _contents(entry, ACTIVE_CODE) == "Running shoes"


class TestOnDiskContents:
    @pytest.fixture
    def hass_config_dir(self, tmp_path):
        return str(tmp_path)

    @pytest.fixture
    def hass_storage(self, tmp_path, monkeypatch):
        """Keep the real Store and redirect older plugins without hass_config_dir."""
        monkeypatch.setattr(
            common, "get_test_config_dir", lambda *parts: str(tmp_path.joinpath(*parts))
        )

    async def test_removing_the_entry_removes_its_store(self, hass, tmp_path):
        entry = await _setup(hass, [ACTIVE_CODE])
        path = tmp_path / ".storage" / (STORE_KEY % entry.entry_id)
        await _update_without_time_skip(hass)
        assert path.exists()

        await hass.config_entries.async_remove(entry.entry_id)
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
        await hass.async_block_till_done()

        assert not path.exists()

    async def test_cancel_during_write_keeps_removal_waiting(self, hass, tmp_path):
        entry = await _setup(hass)
        path = tmp_path / ".storage" / (STORE_KEY % entry.entry_id)
        started = asyncio.Event()
        release = threading.Event()
        write = storage.write_utf8_file

        def pause_write(filename, *args, **kwargs):
            if str(filename) == str(path):
                hass.loop.call_soon_threadsafe(started.set)
                assert release.wait(5)
            write(filename, *args, **kwargs)

        with patch.object(storage, "write_utf8_file", new=pause_write):
            update = hass.async_create_task(_update_without_time_skip(hass))
            try:
                await asyncio.wait_for(started.wait(), 5)
                update.cancel()
                await asyncio.sleep(0)
                removal = hass.async_create_task(
                    hass.config_entries.async_remove(entry.entry_id)
                )
                assert entry.state is ConfigEntryState.LOADED
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await update
            await removal
        assert not path.exists()


async def test_a_contents_change_alone_fires_no_event(hass):
    await _setup(hass, [ACTIVE_CODE])
    events = []
    hass.bus.async_listen(f"{DOMAIN}_parcel_status_changed", events.append)
    hass.bus.async_listen(f"{DOMAIN}_parcel_registered", events.append)
    hass.bus.async_listen(f"{DOMAIN}_parcel_delivered", events.append)

    await _call(
        hass,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
    )

    assert events == []


async def test_reapply_reaches_delivered_parcels(hass):
    entry = _config_entry(
        [
            {CONF_TRACKING_CODE: DELIVERED_CODE},
            {CONF_TRACKING_CODE: ACTIVE_CODE},
        ]
    )
    entry.add_to_hass(hass)
    # Keep the (old) delivered parcel visible whatever today's date is.
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_DELIVERED_FILTER_TYPE: "parcels",
            CONF_DELIVERED_FILTER_AMOUNT: 5,
        },
    )
    samples = {
        DELIVERED_CODE: delivered_sample(DELIVERED_CODE),
        ACTIVE_CODE: active_sample(ACTIVE_CODE),
    }
    with patch(
        f"{CLIENT}.async_get_parcel",
        new=AsyncMock(side_effect=lambda code, token=None: samples[code]),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.delivered

    for code in samples:
        await hass.services.async_call(
            DOMAIN,
            "update_contents",
            {CONF_TRACKING_CODE: code, "contents": f"Note {code}"},
            blocking=True,
        )

    published = [*coordinator.data, *coordinator.delivered]
    assert len(published) == 2
    for parcel in published:
        assert parcel["contents"] == f"Note {parcel['barcode']}"


async def test_a_parcel_without_a_barcode_keeps_its_contents(hass):
    real = parcels_module.normalize_parcel

    def barcode_less(raw, **kwargs):
        return {**real(raw, **kwargs), "barcode": None}

    with patch(f"{COORDINATOR}.normalize_parcel", side_effect=barcode_less):
        entry = await _setup(hass, [ACTIVE_CODE])
        coordinator = entry.runtime_data.coordinator
        await hass.services.async_call(
            DOMAIN,
            "update_contents",
            {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
            blocking=True,
        )
        assert coordinator.data[0]["barcode"] is None
        assert coordinator.data[0]["contents"] == "Running shoes"

        with patch(
            f"{CLIENT}.async_get_parcel", new=AsyncMock(return_value=active_sample())
        ):
            await coordinator.async_refresh()
        assert coordinator.data[0]["contents"] == "Running shoes"


async def test_a_response_with_another_barcode_keeps_the_users_text(hass):
    entry = _config_entry([{CONF_TRACKING_CODE: ACTIVE_CODE}])
    entry.add_to_hass(hass)
    with patch(
        f"{CLIENT}.async_get_parcel",
        new=AsyncMock(return_value=active_sample(UNTRACKED)),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.data[0]["barcode"] == UNTRACKED

    await hass.services.async_call(
        DOMAIN,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
        blocking=True,
    )
    assert coordinator.data[0]["contents"] == "Running shoes"

    await hass.services.async_call(
        DOMAIN, "update_contents", {CONF_TRACKING_CODE: ACTIVE_CODE}, blocking=True
    )
    assert coordinator.data[0]["contents"] is None


async def test_the_carriers_own_contents_survive_a_reapply(hass):
    real = parcels_module.normalize_parcel

    def carrier_text(raw, **kwargs):
        return {**real(raw, **kwargs), "contents": "Carrier text"}

    with patch(f"{COORDINATOR}.normalize_parcel", side_effect=carrier_text):
        entry = await _setup(hass, [ACTIVE_CODE])
    coordinator = entry.runtime_data.coordinator
    assert coordinator.data[0]["contents"] == "Carrier text"

    await hass.services.async_call(
        DOMAIN,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
        blocking=True,
    )
    assert coordinator.data[0]["contents"] == "Running shoes"

    await hass.services.async_call(
        DOMAIN, "update_contents", {CONF_TRACKING_CODE: ACTIVE_CODE}, blocking=True
    )
    assert coordinator.data[0]["contents"] == "Carrier text"


async def test_contents_follow_a_saved_min_levering_link(hass):
    """The saved link stands for its shipment number without asking Burd."""
    entry = _config_entry([{CONF_TRACKING_CODE: ACTIVE_CODE, CONF_TOKEN: TOKEN}])
    entry.add_to_hass(hass)
    link = f"https://k.burd.dk/f/{TOKEN}"
    with (
        patch(
            f"{CLIENT}.async_get_parcel", new=AsyncMock(return_value=active_sample())
        ),
        patch(f"{CLIENT}.async_resolve_token", new=AsyncMock()) as resolve,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        for service, text in (("update_contents", "Shoes"), ("track_parcel", "Socks")):
            await hass.services.async_call(
                DOMAIN,
                service,
                {CONF_TRACKING_CODE: link, "contents": text},
                blocking=True,
            )
            assert _contents(entry, ACTIVE_CODE) == text
        await hass.services.async_call(
            DOMAIN, "untrack_parcel", {CONF_TRACKING_CODE: link}, blocking=True
        )
        await hass.async_block_till_done()
    resolve.assert_not_called()
    assert entry.runtime_data.coordinator.contents_store.get(ACTIVE_CODE) is None


async def test_a_contents_change_reaches_the_list_sensor(hass):
    """The sensor publishes the list itself, so it must hold new objects."""
    entry = await _setup(hass, [ACTIVE_CODE])
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_incoming_parcels"
    )
    changes = []
    async_track_state_change_event(hass, entity_id, changes.append)
    await hass.services.async_call(
        DOMAIN,
        "update_contents",
        {CONF_TRACKING_CODE: ACTIVE_CODE, "contents": "Running shoes"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert len(changes) == 1
    assert changes[0].data["old_state"].attributes["parcels"][0]["contents"] is None
