"""Fast polling for power, and the cloud backup's live status: Wall
Connectors, and readings while the gateway can't be reached."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
import homeassistant.helpers.config_validation as cv
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events
import voluptuous_serialize

from custom_components.tesla_tedapi.cloud import live_grid_status, live_readings, live_time, wall_connectors
from custom_components.tesla_tedapi.const import (
    CLOUD_GRID_RETRY_SECONDS,
    CLOUD_LIVE_SECONDS_FLEET,
    DOMAIN,
    EVENT_GRID_OUTAGE,
)
from custom_components.tesla_tedapi.coordinator import FOLLOWER_MISSING_POLLS
from custom_components.tesla_tedapi.diagnostics import async_get_config_entry_diagnostics

from .conftest import DIN, TESLEMETRY, FakePowerwall, cloud, local
from .test_fleet import _setup as _setup_fleet
from .test_storm import ACCOUNT, V1R, _eid, _refresh, _setup

# -- fast polling ----------------------------------------------------------


def _down():
    raise ConnectionError("gateway down")


async def _poll(hass: HomeAssistant, entry) -> None:
    """A scheduled poll (a refresh asked for, as after a write, is a full read)."""
    await entry.runtime_data.coordinator._async_refresh(log_failures=True, scheduled=True)  # noqa: SLF001
    await hass.async_block_till_done()


async def test_fast_polling_reads_only_the_live_values(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R, {"power_interval": 5})
    coordinator = entry.runtime_data.coordinator
    pw = local(fake_powerwall)
    assert coordinator.update_interval == timedelta(seconds=5)
    assert pw.kwargs["cache_seconds"] == 4  # shorter than a poll
    assert coordinator.data["full_read"] is True
    vitals_reads = []
    original = pw.vitals
    pw.vitals = lambda: vitals_reads.append(1) or original()

    FakePowerwall.soe = 62.0  # 60.0 on the app's scale
    await _poll(hass, entry)
    assert coordinator.data["full_read"] is False and not vitals_reads
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "60.0"
    # Everything else is the last full read's.
    assert coordinator.data["packs"] and coordinator.data["firmware_version"]
    assert hass.states.get(_eid(hass, "sensor", "grid_energy_imported")).state == "1000.0"

    coordinator._full_at -= 60  # the polling interval has passed
    await _poll(hass, entry)
    assert coordinator.data["full_read"] is True and vitals_reads

    # A failed read is followed by a full one.
    pw.power = _down
    await _poll(hass, entry)
    assert coordinator.last_update_success is False and coordinator._full_at is None


async def test_a_fast_read_the_gateway_misses_keeps_the_last_readings_once(
        hass: HomeAssistant, fake_powerwall) -> None:
    """2.10.0: the gateway now and then doesn't answer a fast read, or
    answers without readings, for a moment after a settings change. The
    last readings stay for that one poll (not unknown, not a failed
    update), it is counted as a failed read, and a second miss fails."""
    from aiopytedapi import GatewayConnectionError  # noqa: PLC0415

    entry = await _setup(hass, V1R, {"power_interval": 5})
    coordinator = entry.runtime_data.coordinator
    pw = local(fake_powerwall)
    level = _eid(hass, "sensor", "battery_level")
    FakePowerwall.soe = 62.0
    await _poll(hass, entry)
    assert hass.states.get(level).state == "60.0" and coordinator.data["held"] is False
    read_at = coordinator.battery_level_at

    def no_answer():
        raise GatewayConnectionError("no answer from the gateway within 10 s")

    real_level = pw.level
    pw.level = no_answer
    await _poll(hass, entry)
    assert coordinator.last_update_success is True and coordinator.data["held"] is True
    assert hass.states.get(level).state == "60.0"
    assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "3000.0"
    # Not a fresh battery level for a dispatch, and a failed read on Setup health.
    assert coordinator.battery_level_at == read_at
    assert coordinator.read_times.summary(coordinator.read_times.reads[-1].at)["fast"]["failed"] == 1

    # It answers again: fresh readings, and the next miss is held again.
    pw.level = real_level
    FakePowerwall.soe = 72.5
    await _poll(hass, entry)
    assert hass.states.get(level).state == "71.1" and coordinator.data["held"] is False
    # An answer without readings is a miss too.
    pw.level = lambda: None
    with patch.object(FakePowerwall, "grid", None):
        await _poll(hass, entry)
        assert coordinator.data["held"] is True and hass.states.get(level).state == "71.1"
        assert hass.states.get(_eid(hass, "sensor", "grid_status")).state == "up"
        # The second miss in a row fails the update, as before.
        await _poll(hass, entry)
    assert coordinator.last_update_success is False


async def test_a_refused_key_is_never_held(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R, {"power_interval": 5})
    coordinator = entry.runtime_data.coordinator
    await _poll(hass, entry)
    fake_powerwall.v1r_flags = {"key_unknown": True, "pending_verification": False}
    await _poll(hass, entry)
    assert coordinator.last_update_success is False


async def test_fast_polls_do_not_count_as_polls_for_the_follower_repair(hass: HomeAssistant, fake_powerwall) -> None:
    FakePowerwall.battery_blocks = [{"vin": DIN, "type": "Powerwall3"},
                                    {"vin": "1707000-11-J--TG9876543210ZZ", "type": "Powerwall3"}]
    entry = await _setup(hass, V1R, {"power_interval": 5})
    for _ in range(FOLLOWER_MISSING_POLLS + 2):
        await _poll(hass, entry)
    assert entry.runtime_data.coordinator.data["full_read"] is False
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"powerwall_follower_hidden_{entry.entry_id}") is None


async def test_power_interval_is_off_unless_it_is_shorter(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    assert coordinator.update_interval == timedelta(seconds=30)
    assert local(fake_powerwall).kwargs["cache_seconds"] == 5
    await _refresh(hass, entry)
    assert coordinator.data["full_read"] is True  # every read is a full one
    for options, seconds in (({"power_interval": 0}, 30), ({"power_interval": 45}, 30), ({"power_interval": 2}, 5),
                             ({"power_interval": 10, "scan_interval": 10}, 10), ({"power_interval": None}, 30)):
        stand_in = SimpleNamespace(options=options, data=V1R)
        assert coordinator._scan_interval(stand_in) == timedelta(seconds=seconds), options


async def test_power_interval_option(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    assert "power_interval" in result["data_schema"].schema["general"].schema.schema
    assert "cloud_readings" in result["data_schema"].schema["advanced"].schema.schema
    # The frontend must be able to show the form: no plain functions in it.
    voluptuous_serialize.convert(result["data_schema"], custom_serializer=cv.custom_serializer)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "general": {"scan_interval": 30, "power_interval": 2, "restore_export": True},
        "alerts": {"status_alert_events": False, "problem_minutes": 10},
        "dispatch": {"dispatch_floor_reserve": True, "dispatch_max_watts": 5000},
        "advanced": {"tesla_tariff": False, "cloud_readings": True, "diagnostics_gateway_config": False}})
    await hass.async_block_till_done()
    assert entry.options["power_interval"] == 5  # shorter than the minimum: the minimum
    assert entry.options["cloud_readings"] is True
    assert entry.runtime_data.coordinator.update_interval == timedelta(seconds=5)  # reloaded with it


async def test_cloud_readings_not_offered_without_a_cloud_backup(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    # The Advanced section of its own, which says how to set a backup up.
    assert "advanced" not in result["data_schema"].schema
    assert "cloud_readings" not in result["data_schema"].schema["advanced_no_cloud"].schema.schema
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "general": {}, "alerts": {}, "dispatch": {},
        "advanced_no_cloud": {"diagnostics_gateway_config": True}})
    assert entry.options["diagnostics_gateway_config"] is True
    assert "advanced_no_cloud" not in entry.options


# -- the cloud backup's live status ------------------------------------------

WALL_CONNECTOR = "1457768-02-G--WC0123456789"
LIVE = {"response": {
    "solar_power": 1234.44, "battery_power": -500, "grid_power": 20.0, "load_power": 754.4,
    "percentage_charged": 61.23, "storm_mode_active": False, "grid_services_active": False,
    "wall_connectors": [
        {"din": WALL_CONNECTOR, "vin": "5YJ3E1EA0KF000000", "wall_connector_state": 2,
         "wall_connector_fault_state": 2, "wall_connector_power": 7200.44},
        "junk", {"din": ""}]}}


def _live(self, force=False):
    return LIVE


def test_live_time() -> None:
    read = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)
    assert live_time({"timestamp": "2026-11-11T11:25:00+10:30"}, read) == datetime(2026, 11, 11, 0, 55, tzinfo=UTC)
    assert live_time({"timestamp": "2026-11-11T00:58:00Z"}, read) == datetime(2026, 11, 11, 0, 58, tzinfo=UTC)
    # Never later than the read; no time zone, junk or none: the read.
    assert live_time({"timestamp": "2026-11-11T02:00:00Z"}, read) == read
    for live in ({"timestamp": "2026-11-11T00:58:00"}, {"timestamp": "soon"}, {"timestamp": 5}, {}, None):
        assert live_time(live, read) == read


@pytest.mark.parametrize(("island_status", "expected"), [
    ("on_grid", "UP"),
    ("off_grid_intentional", "DOWN"),
    ("off_grid_unintentional", "DOWN"),
    ("off_grid", "DOWN"),
    ("island_status_unknown", None),
    ("future_state", None),
    (None, None),
    (["on_grid"], None),
])
def test_live_grid_status(island_status, expected) -> None:
    now = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)
    stamp = "2026-11-11T11:29:00+10:30"
    live = {"island_status": island_status, "grid_status": "Active", "grid_power": 0, "timestamp": stamp}
    assert live_grid_status(live, now, now, timedelta(minutes=2)) == ((expected, stamp) if expected else None)


@pytest.mark.parametrize("stamp", [None, 123, "bad", "2026-11-11T00:59:59", "2026-11-11T01:01:01Z",
                                  "2026-11-11T00:57:59Z"])
def test_live_grid_status_rejects_unverifiable_samples(stamp) -> None:
    now = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)
    live = {"island_status": "on_grid"}
    if stamp is not None:
        live["timestamp"] = stamp
    assert live_grid_status(live, now, now, timedelta(minutes=2)) is None


@pytest.mark.parametrize("skew", [1, 60])
def test_live_grid_status_caps_small_clock_skew_at_original_read(skew) -> None:
    read_at = datetime(2026, 11, 11, 1, 0, tzinfo=UTC)
    stamp = read_at + timedelta(seconds=skew)
    live = {"island_status": "on_grid", "timestamp": stamp.isoformat()}
    max_age = timedelta(minutes=2)
    expected = ("UP", read_at.isoformat())
    assert live_grid_status(live, read_at, read_at, max_age) == expected
    assert live_grid_status(live, read_at, read_at + timedelta(seconds=30), max_age) == expected
    assert live_grid_status(live, read_at, read_at + max_age + timedelta(seconds=1), max_age) is None


def test_live_status_helpers() -> None:
    live = LIVE["response"]
    assert wall_connectors(live) == {WALL_CONNECTOR: {"power": 7200.4, "state": 2, "fault_state": 2}}
    assert wall_connectors({}) == {} and wall_connectors({"wall_connectors": "x"}) == {}
    assert wall_connectors({"wall_connectors": [{"din": "a", "wall_connector_power": None}]}) == {
        "a": {"power": None, "state": None, "fault_state": None}}
    assert live_readings(live) == {"solar_power": 1234.4, "battery_power": -500.0, "grid_power": 20.0,
                                   "home_power": 754.4, "battery_level": 61.2}
    assert live_readings({"solar_power": None, "grid_power": True}) == {}


async def test_wall_connector_sensors(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, {**V1R, **ACCOUNT})
        power = hass.states.get(_eid(hass, "sensor", f"wall_connector_{WALL_CONNECTOR}_power"))
        assert power.state == "7200.4" and power.attributes["unit_of_measurement"] == "W"
        assert "6789" in power.attributes["friendly_name"]
        assert hass.states.get(_eid(hass, "sensor", f"wall_connector_{WALL_CONNECTOR}_state")).state == "2"
        fault = er.async_get(hass).async_get(_eid(hass, "sensor", f"wall_connector_{WALL_CONNECTOR}_fault_state"))
        assert fault.disabled_by is not None
        # The live status is read at most once a few minutes.
        client = cloud(fake_powerwall).client
        reads = []
        client.get_site_power = lambda force=False: reads.append(1) or LIVE
        await _refresh(hass, entry)
        assert not reads
        # The vehicle's VIN never leaves the cloud client.
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert "5YJ3E1EA0KF000000" not in str(diagnostics) and WALL_CONNECTOR not in str(diagnostics)
        assert diagnostics["data"]["wall_connectors"] == [{"power": 7200.4, "state": 2, "fault_state": 2}]
        # Gone from the live status: unavailable, not a stale reading.
        entry.runtime_data.coordinator.backends[0].live = None
        client.get_site_power = lambda force=False: {"response": {"wall_connectors": []}}
        await _refresh(hass, entry)
        assert hass.states.get(_eid(hass, "sensor", f"wall_connector_{WALL_CONNECTOR}_power")).state == "unavailable"


async def test_wall_connector_through_the_fleet_api(hass: HomeAssistant, fake_powerwall, fleet) -> None:
    """The Owner API comes first and reports no Wall Connector; once it
    fails, the Fleet API sign-in is asked, for the extras and the live status."""
    fleet.live = dict(LIVE["response"])
    entry = await _setup_fleet(hass, {**V1R, **TESLEMETRY, **ACCOUNT}, "owner_then_fleet")
    coordinator = entry.runtime_data.coordinator
    assert coordinator.data["wall_connectors"] == {}
    owner = coordinator.backend("owner_api")
    owner.failures = 3
    for backend in coordinator.backends:
        backend.extras = None
    await _refresh(hass, entry)
    assert coordinator.data["cloud_extras"]["backend"] == "tesla_fleet"
    assert coordinator.backend("tesla_fleet").live is not None and owner.live is None
    assert hass.states.get(_eid(hass, "sensor", f"wall_connector_{WALL_CONNECTOR}_power")).state == "7200.4"


async def test_no_live_status_read_without_a_wall_connector(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT})
    coordinator = entry.runtime_data.coordinator
    assert coordinator.data["wall_connectors"] == {}
    assert coordinator.backends[0].live is None  # nothing needed it


async def test_no_wall_connectors_without_a_cloud_backup(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    assert entry.runtime_data.coordinator.data["wall_connectors"] == {}


async def test_cloud_readings_while_the_gateway_is_down(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, {**V1R, **ACCOUNT}, {"cloud_readings": True})
        solar = hass.states.get(_eid(hass, "sensor", "solar_power"))
        assert solar.state == "3000.0" and "source" not in solar.attributes  # the gateway's own

        fake_powerwall.fail_local = True
        local(fake_powerwall).power = _down
        await _refresh(hass, entry)
        coordinator = entry.runtime_data.coordinator
        assert coordinator.data["readings_source"] == "cloud"
        solar = hass.states.get(_eid(hass, "sensor", "solar_power"))
        assert solar.state == "1234.4" and solar.attributes["source"] == "cloud"
        # How old the cloud's reading is: when it was read (no timestamp in it).
        assert solar.attributes["last_updated"] == coordinator.backends[0].live_at.isoformat()
        assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "61.2"
        assert hass.states.get(_eid(hass, "sensor", "battery_charge_power")).state == "500.0"
        assert hass.states.get(_eid(hass, "sensor", "home_power")).state == "754.4"
        # Only what the live status has: no energy counters, no raw state of energy.
        assert hass.states.get(_eid(hass, "sensor", "grid_energy_imported")).state == "unavailable"
        assert hass.states.get(_eid(hass, "sensor", "battery_soe")).state == "unavailable"
        # The flows are the gateway's readings only.
        assert coordinator.flows.last is None


async def test_cloud_grid_states_and_local_recovery(hass: HomeAssistant, fake_powerwall, fleet) -> None:
    stamp = datetime.now(UTC).isoformat()
    fleet.live = {"grid_status": "Active", "island_status": "off_grid_intentional", "timestamp": stamp}
    entry = await _setup_fleet(hass, {**V1R, **TESLEMETRY}, options={"cloud_readings": True})
    coordinator = entry.runtime_data.coordinator
    events = async_capture_events(hass, EVENT_GRID_OUTAGE)
    status = _eid(hass, "sensor", "grid_status")
    connected = _eid(hass, "binary_sensor", "grid_connected")

    assert hass.states.get(status).state == "up"
    assert hass.states.get(connected).state == "on"
    assert coordinator.backends[0].live is None  # the settings/extras check may read the endpoint

    fake_powerwall.fail_local = True
    local(fake_powerwall).power = _down
    await _refresh(hass, entry)
    assert hass.states.get(status).state == "down"
    assert hass.states.get(connected).state == "off"
    assert hass.states.get(connected).attributes["grid_status"] == "DOWN"
    for entity in (status, connected):
        assert hass.states.get(entity).attributes["source"] == "cloud"
        assert hass.states.get(entity).attributes["last_updated"] == stamp
    assert coordinator.data.get("grid_status") is None
    assert not events and not fleet.posts

    fleet.live = {**fleet.live, "island_status": "on_grid", "grid_power": 0}
    coordinator.backends[0].live = None
    await _refresh(hass, entry)
    assert hass.states.get(status).state == "up"
    assert hass.states.get(connected).state == "on"

    # A successful HTTP refresh can still return an old sample.
    fleet.live = {**fleet.live, "timestamp": (datetime.now(UTC) - timedelta(minutes=3)).isoformat()}
    coordinator.backends[0].live = None
    await _refresh(hass, entry)
    assert hass.states.get(status).state == hass.states.get(connected).state == "unavailable"
    assert hass.states.get(_eid(hass, "sensor", "grid_power")).state == "0.0"

    fleet.live = {**fleet.live, "timestamp": stamp}
    coordinator.backends[0].live = None
    await _refresh(hass, entry)
    assert hass.states.get(connected).state == "on"
    assert not events and not fleet.posts

    # Local SYNCING takes priority over the last cloud UP.
    fake_powerwall.grid = "SYNCING"
    fake_powerwall.fail_local = False
    await _refresh(hass, entry)
    assert hass.states.get(status).state == "syncing"
    assert hass.states.get(connected).state == "off"
    assert all("source" not in hass.states.get(entity).attributes for entity in (status, connected))


async def test_grid_fallback_uses_next_backend_without_replacing_power(hass: HomeAssistant, fake_powerwall,
                                                                      fleet) -> None:
    stamp = datetime.now(UTC).isoformat()
    fleet.live = {"grid_power": 900, "island_status": "off_grid_unintentional", "timestamp": stamp}
    owner = {"response": {"grid_power": 100, "grid_status": "Active", "timestamp": stamp}}
    with patch.object(FakePowerwall, "_site_power", lambda self, force=False: owner):
        fake_powerwall.fail_local = True
        entry = await _setup_fleet(hass, {**V1R, **ACCOUNT, **TESLEMETRY}, "owner_then_fleet",
                                   {"cloud_readings": True})
        coordinator = entry.runtime_data.coordinator
        status = _eid(hass, "sensor", "grid_status")
        connected = _eid(hass, "binary_sensor", "grid_connected")
        assert hass.states.get(status).state == "down"
        assert hass.states.get(connected).state == "off"
        assert hass.states.get(_eid(hass, "sensor", "grid_power")).state == "100.0"
        assert coordinator.data.get("grid_status") is None

        # A usable Owner sample takes precedence over a conflicting Fleet sample.
        owner["response"]["island_status"] = "on_grid"
        coordinator.backends[0].live = None
        await _refresh(hass, entry)
        assert hass.states.get(status).state == "up"
        assert hass.states.get(connected).state == "on"

        # Lose both reports: the previous enabled state must disappear.
        owner["response"].pop("island_status")
        fleet.live = {}
        for backend in coordinator.backends:
            backend.live = None
        await _refresh(hass, entry)
        assert hass.states.get(status).state == hass.states.get(connected).state == "unavailable"


async def test_grid_fallback_reads_the_next_backend_less_often_without_a_grid_state(
        hass: HomeAssistant, fake_powerwall, fleet) -> None:
    """The site offline to Tesla too: no backend has a usable grid state. The
    one read only for it is then read every CLOUD_GRID_RETRY_SECONDS, not at
    its own cadence."""
    stamp = datetime.now(UTC).isoformat()
    fleet.live = {"grid_power": 900, "timestamp": stamp}
    owner = {"response": {"grid_power": 100, "grid_status": "Active", "timestamp": stamp}}

    def aged(backend, seconds: float) -> None:
        backend.live = (backend.live[0] - seconds, backend.live[1])

    with patch.object(FakePowerwall, "_site_power", lambda self, force=False: owner):
        fake_powerwall.fail_local = True
        entry = await _setup_fleet(hass, {**V1R, **ACCOUNT, **TESLEMETRY}, "owner_then_fleet",
                                   {"cloud_readings": True})
        fleet_backend = entry.runtime_data.coordinator.backends[1]
        status = _eid(hass, "sensor", "grid_status")
        assert hass.states.get(status).state == "unavailable"
        reads = fleet.reads.count("live_status")
        assert reads >= 1
        # Past its own cadence, within the retry time: not read again.
        aged(fleet_backend, CLOUD_LIVE_SECONDS_FLEET + 60)
        await _refresh(hass, entry)
        assert fleet.reads.count("live_status") == reads
        aged(fleet_backend, CLOUD_GRID_RETRY_SECONDS)
        fleet.live = {**fleet.live, "island_status": "on_grid", "timestamp": datetime.now(UTC).isoformat()}
        await _refresh(hass, entry)
        assert fleet.reads.count("live_status") == reads + 1
        assert hass.states.get(status).state == "up"
        # With a usable state, at its own cadence again.
        aged(fleet_backend, CLOUD_LIVE_SECONDS_FLEET + 1)
        fleet.live = {**fleet.live, "timestamp": datetime.now(UTC).isoformat()}
        await _refresh(hass, entry)
        assert fleet.reads.count("live_status") == reads + 2


async def test_cloud_readings_include_the_battery_energy(hass: HomeAssistant, fake_powerwall) -> None:
    """2.9.0: Battery energy remaining and Battery full capacity (the pair
    Predbat reads) come from the live status too, on the gateway's scale."""
    live = {"response": {**LIVE["response"], "energy_left": 16321.5, "total_pack_energy": 27000}}
    with patch.object(FakePowerwall, "_site_power", lambda self, force=False: live):
        entry = await _setup(hass, {**V1R, **ACCOUNT}, {"cloud_readings": True})
        fake_powerwall.fail_local = True
        local(fake_powerwall).power = _down
        await _refresh(hass, entry)
    remaining = hass.states.get(_eid(hass, "sensor", "battery_energy_remaining"))
    assert remaining.state == "16.32" and remaining.attributes["source"] == "cloud"
    assert remaining.attributes["usable_kwh"] == round(16.32 - 27.0 * 0.05, 2)
    full = hass.states.get(_eid(hass, "sensor", "battery_full_capacity"))
    assert full.state == "27.0" and full.attributes["source"] == "cloud"
    assert hass.states.get(_eid(hass, "sensor", "battery_health")).state == "unavailable"


def test_live_battery_energy() -> None:
    from custom_components.tesla_tedapi.cloud import live_readings  # noqa: PLC0415

    readings = live_readings({"energy_left": 0, "total_pack_energy": 0})
    assert readings == {"battery_remaining_kwh": 0.0}  # an empty battery, but no capacity of 0
    assert "battery_usable_kwh" not in readings
    assert live_readings({"energy_left": 1000, "total_pack_energy": 27000})["battery_usable_kwh"] == 0.0
    assert live_readings({"energy_left": "x", "total_pack_energy": None}) == {}


async def test_no_cloud_readings_unless_the_option_is_on(hass: HomeAssistant, fake_powerwall) -> None:
    live = {"response": {**LIVE["response"], "island_status": "on_grid", "timestamp": datetime.now(UTC).isoformat()}}
    with patch.object(FakePowerwall, "_site_power", lambda self, force=False: live):
        entry = await _setup(hass, {**V1R, **ACCOUNT})
        fake_powerwall.fail_local = True
        local(fake_powerwall).power = _down
        await _refresh(hass, entry)
        assert "readings_source" not in entry.runtime_data.coordinator.data
        entities = (("sensor", "solar_power"), ("sensor", "grid_status"), ("binary_sensor", "grid_connected"))
        for platform, key in entities:
            assert hass.states.get(_eid(hass, platform, key)).state == "unavailable"


async def test_cloud_live_read_failing(hass: HomeAssistant, fake_powerwall) -> None:
    """The live status can't be read: no readings, no error."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"cloud_readings": True})
    fake_powerwall.fail_local = True
    local(fake_powerwall).power = _down
    cloud(fake_powerwall).client.get_site_power = lambda force=False: _down()
    await _refresh(hass, entry)
    coordinator = entry.runtime_data.coordinator
    assert coordinator.last_update_success and "readings_source" not in coordinator.data
    assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "unavailable"


async def test_setting_change_shows_at_once_with_fast_polling(hass: HomeAssistant, fake_powerwall) -> None:
    """The refresh after a write is a full read, not a fast one: the new
    setting shows straight away."""
    entry = await _setup(hass, V1R, {"power_interval": 5})
    eid = _eid(hass, "select", "operation_mode")
    await hass.services.async_call("select", "select_option", {"entity_id": eid, "option": "backup"}, blocking=True)
    await hass.async_block_till_done()
    assert entry.runtime_data.coordinator.data["full_read"] is True
    assert hass.states.get(eid).state == "backup"
