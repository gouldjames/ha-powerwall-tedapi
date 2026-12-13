"""2.10.0: Own use energy. What the Powerwall used itself: the gateway counts
its conversion and standby use as home consumption, the flows into the home
don't have it. Derived between full readings; never for a gap."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
import pytest

from custom_components.tesla_tedapi.flows import OWN_USE_SLACK_KWH, EnergyFlows

from .conftest import FakePowerwall, local
from .test_storm import V1R, _eid, _setup

T0 = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)
COUNTERS = {"solar_energy_produced": 100.0, "battery_energy_charged": 50.0, "battery_energy_discharged": 40.0,
            "grid_energy_imported": 200.0, "grid_energy_exported": 30.0, "home_energy_consumed": 280.0}


def _home(gained: float) -> dict[str, float]:
    return {**COUNTERS, "home_energy_consumed": COUNTERS["home_energy_consumed"] + gained}


def _run(flows: EnergyFlows, polls: int, per_poll_kwh, start: int = 0, base: float = 0.0) -> float:
    """1 kW from the grid into the home, a full reading every 30 s; the home
    counter gains per_poll_kwh(i) at poll i. Returns the counter's gain."""
    gained = base
    for i in range(start + 1, start + polls + 1):
        gained += per_poll_kwh(i)
        flows.update(T0 + timedelta(seconds=30 * i), 0, 0, 1000, 1000, counters=_home(gained))
    return gained


def test_the_home_counter_less_the_flows_into_the_home() -> None:
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    assert flows.own_use == 0.0
    _run(flows, 120, lambda i: 1.1 / 120)  # an hour: the counter says 1.1 kWh, the readings 1.0
    assert flows.totals["grid_to_home"] == pytest.approx(1.0)
    assert flows.own_use == pytest.approx(0.1)


def test_fast_polls_between_full_readings_count() -> None:
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    for i in range(1, 6):  # five fast polls, without the counters
        flows.update(T0 + timedelta(seconds=5 * i), 0, 0, 1000, 1000)
    flows.update(T0 + timedelta(seconds=30), 0, 0, 1000, 1000, counters=_home(0.010))
    assert flows.own_use == pytest.approx(0.010 - 1000 * 30 / 3_600_000)


def test_the_value_never_falls() -> None:
    """The counter ticks behind the readings now and then: the sum dips, the
    value shown waits for it."""
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    gained = _run(flows, 10, lambda i: 0.010)
    shown = flows.own_use
    assert shown == pytest.approx(10 * (0.010 - 1000 * 30 / 3_600_000))
    gained = _run(flows, 3, lambda i: 0.0, start=10, base=gained)  # the counter stands still
    assert flows.own_use == shown and flows.own_use_sum < shown
    _run(flows, 1, lambda i: 0.040, start=13, base=gained)  # and catches up
    assert flows.own_use == pytest.approx(14 * (0.010 - 1000 * 30 / 3_600_000))


def test_a_counter_that_lost_ground_cant_stall_it() -> None:
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    gained = _run(flows, 400, lambda i: 0.0)  # the counter stuck for over 3 hours: -3.3 kWh
    assert flows.own_use == 0.0 and flows.own_use_sum == pytest.approx(-OWN_USE_SLACK_KWH)
    _run(flows, 120, lambda i: 0.0150, start=400, base=gained)  # +0.8 kWh over the next hour
    assert flows.own_use == pytest.approx(0.8 - OWN_USE_SLACK_KWH)


def test_nothing_for_a_gap_a_jump_or_a_counter_that_cant_be_used() -> None:
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    # A gap: filled into the flows from the counters, which says nothing about own use.
    flows.pause()
    flows.update(T0 + timedelta(hours=1), 0, 0, 1000, 1000,
                 counters={**_home(1.5), "grid_energy_imported": COUNTERS["grid_energy_imported"] + 1.5})
    assert flows.filled_gaps == 1 and flows.own_use == 0.0
    # The counter jumped (seen after firmware updates): not the Powerwall.
    flows.update(T0 + timedelta(hours=1, seconds=30), 0, 0, 1000, 1000, counters=_home(60.0))
    assert flows.own_use == 0.0
    # Lower, then missing.
    flows.update(T0 + timedelta(hours=1, seconds=60), 0, 0, 1000, 1000, counters=_home(59.0))
    flows.update(T0 + timedelta(hours=1, seconds=90), 0, 0, 1000, 1000,
                 counters={**COUNTERS, "home_energy_consumed": None})
    flows.update(T0 + timedelta(hours=1, seconds=120), 0, 0, 1000, 1000, counters=_home(59.1))
    assert flows.own_use == 0.0 and flows.own_use_sum == 0.0


def test_it_survives_a_restart() -> None:
    flows = EnergyFlows(30)
    flows.update(T0, 0, 0, 1000, 1000, counters=COUNTERS)
    _run(flows, 120, lambda i: 1.1 / 120)
    again = EnergyFlows(30)
    again.restore(flows.as_dict())
    assert again.own_use == pytest.approx(0.1) and again.own_use_sum == flows.own_use_sum
    for junk in (None, "x", [1], [1, "x"], [0.0, -1.0]):
        other = EnergyFlows(30)
        other.restore({**flows.as_dict(), "own_use": junk})
        assert other.own_use == 0.0 and other.totals["grid_to_home"] == pytest.approx(1.0)


async def test_own_use_sensor(hass: HomeAssistant, fake_powerwall, freezer) -> None:
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    entity_id = _eid(hass, "sensor", "own_use_energy")
    assert entity_id == "sensor.powerwall_tedapi_own_use_energy"
    state = hass.states.get(entity_id)
    assert state.state == "0.0" and state.name == "Powerwall TEDAPI Own use energy"
    assert state.attributes["state_class"] == "total_increasing" and state.attributes["device_class"] == "energy"

    # 30 s at 2.6 kW into the home (21.7 Wh by the readings); the counter gains 30 Wh.
    aggregates = local(fake_powerwall).poll("/api/meters/aggregates")
    later = {**aggregates, "load": {**aggregates["load"],
                                    "energy_imported": aggregates["load"]["energy_imported"] + 30}}
    freezer.tick(timedelta(seconds=30))
    with patch.object(FakePowerwall, "poll", lambda self, path: later):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.flows.own_use == pytest.approx(0.030 - 2600 * 30 / 3_600_000, abs=1e-4)
    assert hass.states.get(entity_id).state == "0.008"
