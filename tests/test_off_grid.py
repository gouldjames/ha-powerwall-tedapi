"""Go off-grid and reconnect (local, signed v1r): checks before and after each
command, automatic reconnect, and a run that survives a reload."""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.tesla_tedapi.const import DOMAIN, EVENT_GRID_OUTAGE, EVENT_OFF_GRID_ENDED

from .conftest import DIN, local
from .test_storm import V1R, WIFI, _eid, _refresh, _setup


async def _go(hass: HomeAssistant, **data) -> dict:
    return await hass.services.async_call(DOMAIN, "go_off_grid", {"confirm": True, **data},
                                          blocking=True, return_response=True)


def _grid_attrs(hass: HomeAssistant) -> dict:
    return dict(hass.states.get(_eid(hass, "binary_sensor", "grid_connected")).attributes)


def _islands(fake) -> list:
    return [w for w in local(fake).writes if w[0] == "island"]


async def test_go_off_grid_and_reconnect(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)

    response = await _go(hass, duration_minutes=60)
    await hass.async_block_till_done()
    assert _islands(fake_powerwall) == [("island", 6)]
    assert response["grid_status"] == "DOWN"
    attrs = _grid_attrs(hass)
    assert attrs["off_grid_run"] is True
    assert attrs["reconnect_at"] is not None
    assert attrs["reconnect_below"] == 20.0  # the backup reserve
    assert hass.states.get(_eid(hass, "binary_sensor", "grid_connected")).state == "off"

    response = await hass.services.async_call(DOMAIN, "reconnect_grid", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert response["grid_status"] == "SYNCING"
    assert _islands(fake_powerwall)[-1] == ("island", 1)
    assert _grid_attrs(hass)["off_grid_run"] is False
    assert _grid_attrs(hass)["last_end_reason"] == "requested"
    assert [e.data["reason"] for e in events] == ["requested"]


async def test_go_off_grid_needs_confirm(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "go_off_grid", {"confirm": False}, blocking=True)
    assert _islands(fake_powerwall) == []


async def test_go_off_grid_needs_v1r(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, WIFI)
    with pytest.raises(ServiceValidationError):
        await _go(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "reconnect_grid", {}, blocking=True)


async def test_go_off_grid_only_from_the_grid(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    fake_powerwall.grid = "DOWN"
    await _refresh(hass, entry)
    with pytest.raises(ServiceValidationError):
        await _go(hass)
    assert _islands(fake_powerwall) == []


async def test_go_off_grid_refused_on_low_battery(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)  # battery 50 %
    with pytest.raises(ServiceValidationError):
        await _go(hass, min_soc=60)
    assert _islands(fake_powerwall) == []


@pytest.mark.parametrize("curtailment", [False, True])
async def test_go_off_grid_needs_a_known_reserve(hass: HomeAssistant, fake_powerwall, curtailment) -> None:
    """Without min_soc the run reconnects at the backup reserve: while the
    reserve isn't known it doesn't start, rather than run with no floor."""
    entry = await _setup(hass, V1R)
    entry.runtime_data.coordinator.data["reserve"] = None
    with pytest.raises(ServiceValidationError) as err:
        await _go(hass, curtailment=curtailment)
    assert err.value.translation_key == "off_grid_reserve_unknown"
    assert _islands(fake_powerwall) == []
    await _go(hass, min_soc=30)
    assert entry.runtime_data.off_grid.state.min_soc == 30


async def test_go_off_grid_refused_by_gateway(hass: HomeAssistant, fake_powerwall, hass_storage) -> None:
    """Refused: taken back all the same (the answer may have been lost). The
    take-back refused too, the request is watched until the grid shows it
    never went off, then dropped without an event."""
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    fake_powerwall.contactor_answers = False
    fake_powerwall.contactor_moves = False
    with pytest.raises(HomeAssistantError):
        await _go(hass)
    assert _islands(fake_powerwall) == [("island", 6), ("island", 1)]
    session = entry.runtime_data.off_grid
    assert session.state is not None and session.state.confirmed is False
    assert hass_storage[f"{DOMAIN}.{entry.entry_id}.off_grid"]["data"]["confirmed"] is False
    with patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_WAIT_SECONDS", 0):
        await _refresh(hass, entry)
    assert session.state is None and session.last_end_reason is None
    assert _grid_attrs(hass)["off_grid_run"] is False
    assert f"{DOMAIN}.{entry.entry_id}.off_grid" not in hass_storage
    assert events == []


async def test_lost_answer_is_watched_as_a_run(hass: HomeAssistant, fake_powerwall) -> None:
    """The gateway went off-grid but its answer, and the take-back, were
    lost: the request becomes a watched run once the grid shows off, and
    reconnects at its reconnect level."""
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    pw = local(fake_powerwall)

    def lost(confirm=False):
        fake_powerwall.grid = "DOWN"
        raise ConnectionError("no answer")

    with patch.object(pw, "go_off_grid", side_effect=lost), \
            patch.object(pw, "reconnect_grid", side_effect=ConnectionError("no answer")), \
            pytest.raises(HomeAssistantError):
        await _go(hass, min_soc=40)
    session = entry.runtime_data.off_grid
    assert session.state is not None and session.state.confirmed is False
    await _refresh(hass, entry)
    assert session.state.confirmed is True
    fake_powerwall.soe = 42.0  # 39 % on the app scale
    await _refresh(hass, entry)
    assert session.state is None
    assert [e.data["reason"] for e in events] == ["min_soc"]


async def test_failed_take_back_raises_no_repair(hass: HomeAssistant, fake_powerwall) -> None:
    """A request the gateway never showed taking effect, at its end time
    with the reconnect refused: retried, without the repair that says the
    house runs on the battery."""
    entry = await _setup(hass, V1R)
    fake_powerwall.contactor_answers = False
    fake_powerwall.contactor_moves = False
    with pytest.raises(HomeAssistantError):
        await _go(hass, duration_minutes=30)
    session = entry.runtime_data.off_grid
    session.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    entry.runtime_data.coordinator.data["local_ok"] = False  # the grid's state unknown
    session._check()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.state is not None and session._retry_at is not None
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"off_grid_reconnect_failed_{entry.entry_id}") is None


async def test_go_off_grid_not_confirmed_is_taken_back(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    fake_powerwall.contactor_moves = False
    with patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_WAIT_SECONDS", 0), \
            pytest.raises(HomeAssistantError):
        await _go(hass)
    assert _islands(fake_powerwall) == [("island", 6), ("island", 1)]
    assert _grid_attrs(hass)["off_grid_run"] is False


async def test_reconnect_not_confirmed(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    await _go(hass)
    fake_powerwall.contactor_moves = False
    with patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_WAIT_SECONDS", 0), \
            pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "reconnect_grid", {}, blocking=True)
    assert _grid_attrs(hass)["off_grid_run"] is True


async def test_reconnects_at_the_end(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _go(hass, duration_minutes=30)
    entry.runtime_data.off_grid.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    await _refresh(hass, entry)
    assert _islands(fake_powerwall)[-1] == ("island", 1)
    assert [e.data["reason"] for e in events] == ["completed"]


async def test_reconnects_on_low_battery(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _go(hass, min_soc=40)
    fake_powerwall.soe = 42.0  # 39 % on the app scale
    await _refresh(hass, entry)
    assert _islands(fake_powerwall)[-1] == ("island", 1)
    assert [e.data["reason"] for e in events] == ["min_soc"]


async def test_reconnected_elsewhere(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _go(hass)
    session = entry.runtime_data.off_grid
    session.state.started -= timedelta(minutes=5)
    fake_powerwall.grid = "UP"  # e.g. reconnected in the Tesla app
    await _refresh(hass, entry)
    assert session.state is None
    assert _islands(fake_powerwall) == [("island", 6)]
    assert [e.data["reason"] for e in events] == ["reconnected_elsewhere"]


async def test_failed_reconnect_raises_repair_and_retries(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _go(hass, duration_minutes=30)
    session = entry.runtime_data.off_grid
    session.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    fake_powerwall.contactor_answers = False
    await _refresh(hass, entry)
    issue_id = f"off_grid_reconnect_failed_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert session.state is not None

    # Not again before the retry time.
    tries = len(_islands(fake_powerwall))
    await _refresh(hass, entry)
    assert len(_islands(fake_powerwall)) == tries

    fake_powerwall.contactor_answers = True
    session._retry_at = 0
    await _refresh(hass, entry)
    assert session.state is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_reconnect_error_inside_the_connection_raises_the_repair(hass: HomeAssistant, fake_powerwall) -> None:
    """The automatic reconnect failing with an error from pypowerwall (not a
    refusal) used to raise no repair."""
    entry = await _setup(hass, V1R)
    await _go(hass, duration_minutes=30)
    session = entry.runtime_data.off_grid
    session.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    with patch.object(local(fake_powerwall), "reconnect_grid", side_effect=ConnectionError("no answer")):
        await _refresh(hass, entry)
        assert ir.async_get(hass).async_get_issue(
            DOMAIN, f"off_grid_reconnect_failed_{entry.entry_id}") is not None
        assert session.state is not None and session._retry_at is not None
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call(DOMAIN, "reconnect_grid", {}, blocking=True)
        assert err.value.translation_key == "contactor_refused"
    with patch.object(local(fake_powerwall), "schedule_max_backup", side_effect=TimeoutError("slow")), \
            pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "start_max_backup", {"duration_minutes": 60}, blocking=True)
    assert err.value.translation_key == "backup_event_refused"


async def test_run_survives_a_reload(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _go(hass, duration_minutes=30, min_soc=10)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = entry.runtime_data.off_grid.state
    assert state is not None and state.min_soc == 10 and state.ends is not None
    assert _grid_attrs(hass)["off_grid_run"] is True

    # Back on the grid by the next load: the saved run is dropped.
    fake_powerwall.grid = "UP"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.off_grid.state is None
    assert _grid_attrs(hass)["off_grid_run"] is False


async def test_removing_the_entry_forgets_the_run(hass: HomeAssistant, fake_powerwall, hass_storage) -> None:
    entry: MockConfigEntry = await _setup(hass, V1R)
    await _go(hass)
    await hass.async_block_till_done()
    key = f"{DOMAIN}.{entry.entry_id}.off_grid"
    assert key in hass_storage
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_take_back_failure_is_logged(hass: HomeAssistant, fake_powerwall, caplog) -> None:
    await _setup(hass, V1R)
    fake_powerwall.contactor_moves = False
    pw = local(fake_powerwall)
    pw.reconnect_grid = lambda: None  # the take-back is refused
    with patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_WAIT_SECONDS", 0), \
            pytest.raises(HomeAssistantError):
        await _go(hass)
    assert "Could not take back the off-grid request" in caplog.text


async def test_waits_between_status_reads(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    fake_powerwall.contactor_moves = False
    with patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_WAIT_SECONDS", 0.05), \
            patch("custom_components.tesla_tedapi.off_grid.CONTACTOR_POLL_SECONDS", 0.01), \
            pytest.raises(HomeAssistantError):
        await _go(hass)


async def test_broken_saved_run_is_dropped(hass: HomeAssistant, fake_powerwall, hass_storage) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, minor_version=2)
    hass_storage[f"{DOMAIN}.{entry.entry_id}.off_grid"] = {
        "version": 1, "key": f"{DOMAIN}.{entry.entry_id}.off_grid", "data": {"started": "not a time"}}
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.off_grid.state is None


async def test_end_timer_reconnects(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _go(hass, duration_minutes=1)
    session = entry.runtime_data.off_grid
    session.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    session._at_end(dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [e.data["reason"] for e in events] == ["completed"]


async def test_no_battery_check_without_readings(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _go(hass, min_soc=45)
    entry.runtime_data.coordinator.data["local_ok"] = False
    session = entry.runtime_data.off_grid
    assert session._soc() is None
    session._check()
    assert session.state is not None
    await session._async_end("requested")
    await session._async_end("requested")  # nothing left to end


async def _tick(hass: HomeAssistant, seconds: int = 61) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_go_off_grid_needs_a_fresh_battery_level(hass: HomeAssistant, fake_powerwall) -> None:
    """With a reconnect level, an old battery level is read once more; if
    that gives none, the run doesn't start (its level couldn't be checked)."""
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    coordinator.battery_level_at = dt_util.utcnow() - timedelta(hours=1)
    with patch.object(coordinator, "async_read_battery_level", return_value=False), \
            pytest.raises(ServiceValidationError) as err:
        await _go(hass)
    assert err.value.translation_key == "off_grid_battery_level_unknown"
    assert _islands(fake_powerwall) == []
    # The extra read gives a fresh level: it starts.
    await _go(hass)
    assert entry.runtime_data.off_grid.state is not None
    assert (dt_util.utcnow() - coordinator.battery_level_at).total_seconds() < 60


async def test_reconnects_without_a_recent_battery_level(hass: HomeAssistant, fake_powerwall) -> None:
    """While no reading comes (here no poll at all), the minute check
    reconnects once the battery level is too old to check the reconnect
    level, rather than let the house drain the battery unseen."""
    entry = await _setup(hass, V1R)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _go(hass, duration_minutes=120)
    await hass.async_block_till_done()
    session = entry.runtime_data.off_grid
    coordinator = entry.runtime_data.coordinator
    coordinator.data["local_ok"] = False
    await _tick(hass)
    assert session.state is not None  # the level is still recent
    coordinator.battery_level_at = dt_util.utcnow() - timedelta(minutes=11)
    session.state.started -= timedelta(minutes=11)
    await _tick(hass)
    assert session.state is None
    assert _islands(fake_powerwall)[-1] == ("island", 1)
    assert [e.data["reason"] for e in events] == ["no_reading"]


async def test_no_reading_counts_from_the_start_of_the_run(hass: HomeAssistant, fake_powerwall) -> None:
    """A run picked up after a restart while the gateway gave no level yet
    has the time since it started to get one."""
    entry = await _setup(hass, V1R)
    await _go(hass)
    await hass.async_block_till_done()
    session = entry.runtime_data.off_grid
    entry.runtime_data.coordinator.battery_level_at = None
    session._check()
    assert session.state is not None
    session.state.started -= timedelta(minutes=11)
    session._check()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert session.state is None and session.last_end_reason == "no_reading"


async def test_no_reconnect_level_no_reading_check(hass: HomeAssistant, fake_powerwall) -> None:
    """A run saved without a reconnect level (by an earlier version) ends only at its
    end time or when asked to."""
    entry = await _setup(hass, V1R)
    await _go(hass)
    await hass.async_block_till_done()
    session = entry.runtime_data.off_grid
    session.state.min_soc = None
    session.state.started -= timedelta(hours=2)
    entry.runtime_data.coordinator.battery_level_at = None
    await _tick(hass)
    assert session.state is not None


async def test_minute_check_retries_a_failed_reconnect(hass: HomeAssistant, fake_powerwall) -> None:
    """A failed automatic reconnect is tried again every minute, also while
    polls don't update the listeners."""
    entry = await _setup(hass, V1R)
    await _go(hass, duration_minutes=30)
    session = entry.runtime_data.off_grid
    session.state.ends = dt_util.utcnow() - timedelta(seconds=1)
    fake_powerwall.contactor_answers = False
    await _tick(hass)
    assert session.state is not None and session._retry_at is not None
    fake_powerwall.contactor_answers = True
    session._retry_at = 0
    await _tick(hass)
    assert session.state is None and session.last_end_reason == "completed"


def _saved(entry: MockConfigEntry, hass_storage, seconds_ago: float, **extra) -> None:
    hass_storage[f"{DOMAIN}.{entry.entry_id}.off_grid"] = {
        "version": 1, "key": f"{DOMAIN}.{entry.entry_id}.off_grid", "data": {
            "started": (dt_util.utcnow() - timedelta(seconds=seconds_ago)).isoformat(), "ends": None,
            "min_soc": 20.0, "curtailment": False, **extra}}


async def _load(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_run_is_saved_before_the_command(hass: HomeAssistant, fake_powerwall, hass_storage) -> None:
    entry = await _setup(hass, V1R)
    key = f"{DOMAIN}.{entry.entry_id}.off_grid"
    pw = local(fake_powerwall)
    seen = []
    original = pw.go_off_grid
    pw.go_off_grid = lambda confirm=False: seen.append(dict(hass_storage[key]["data"])) or original(confirm)
    await _go(hass, min_soc=30)
    assert seen and seen[0]["confirmed"] is False and seen[0]["min_soc"] == 30
    assert "confirmed" not in hass_storage[key]["data"]  # confirmed once the grid showed off


async def test_restart_while_the_contactor_moved(hass: HomeAssistant, fake_powerwall, hass_storage) -> None:
    """Home Assistant stopped between the command and its confirmation: the
    run is picked up and watched, and not counted as a grid outage."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, minor_version=2, title="Powerwall")
    _saved(entry, hass_storage, 20, confirmed=False)
    fake_powerwall.grid = "DOWN"
    outages = async_capture_events(hass, EVENT_GRID_OUTAGE)
    await _load(hass, entry)
    state = entry.runtime_data.off_grid.state
    assert state is not None and state.confirmed is True and state.min_soc == 20.0
    assert "confirmed" not in hass_storage[f"{DOMAIN}.{entry.entry_id}.off_grid"]["data"]
    assert outages == []
    assert entry.runtime_data.coordinator.outages.summary(dt_util.utcnow())["total_count"] == 0


@pytest.mark.parametrize(("seconds_ago", "watched"), [(20, True), (600, False)])
async def test_restart_before_the_contactor_moved(hass: HomeAssistant, fake_powerwall, hass_storage,
                                                  seconds_ago, watched) -> None:
    """Still on the grid at the restart: watched while the contactor may
    still open, else dropped without an event."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, minor_version=2, title="Powerwall")
    _saved(entry, hass_storage, seconds_ago, confirmed=False)
    events = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await _load(hass, entry)
    session = entry.runtime_data.off_grid
    assert (session.state is not None) is watched
    assert events == []
    if watched:
        fake_powerwall.grid = "DOWN"  # it opened after all
        await _refresh(hass, entry)
        assert session.state.confirmed is True


async def test_no_reading_repair_clears_when_readings_return(hass: HomeAssistant, fake_powerwall) -> None:
    """The gateway is out of reach: the no_reading reconnect fails too, with
    the repair (no level shown). Once a fresh reading says the battery is
    above the reconnect level, no reconnect is needed: the repair goes and
    nothing more is sent."""
    entry = await _setup(hass, V1R)
    await _go(hass, duration_minutes=120)
    await hass.async_block_till_done()
    session = entry.runtime_data.off_grid
    coordinator = entry.runtime_data.coordinator
    coordinator.data["local_ok"] = False
    coordinator.battery_level_at = dt_util.utcnow() - timedelta(minutes=11)
    session.state.started -= timedelta(minutes=11)
    issue_id = f"off_grid_reconnect_failed_{entry.entry_id}"
    with patch.object(local(fake_powerwall), "reconnect_grid", side_effect=ConnectionError("no route")):
        session._check()
        await hass.async_block_till_done(wait_background_tasks=True)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.translation_placeholders == {"soc": "?"}
    assert session.state is not None and session._retry_at is not None
    sent = len(_islands(fake_powerwall))
    coordinator.data["local_ok"] = True
    coordinator.battery_level_at = dt_util.utcnow()
    session._check()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert session._retry_at is None and session.state is not None
    assert len(_islands(fake_powerwall)) == sent
