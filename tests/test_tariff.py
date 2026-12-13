"""Tesla tariff (optional, cloud only): formats, current period, validation,
the option, the sensor and the get/set actions."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
import time
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi import tariff
from custom_components.tesla_tedapi.const import DOMAIN, TARIFF_PENDING_SECONDS

from .conftest import DIN, TARIFF, cloud

V1R = {"connection_mode": "v1r", "host": "192.168.1.50", "wifi_host": "",
       "rsa_key_path": "/tmp/key.pem", "gw_pwd": "ABCDE12345", "scan_interval": 30}
ACCOUNT = {"owners_email": "a@b.c", "owners_authpath": "/tmp", "site_id": 42}

# The same tariff in Tesla's write format (tariff_content_v2), peak raised to 60c.
V2 = {
    "name": "ZeroHero", "utility": "GloBird",
    "seasons": {"Year": {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31, "tou_periods": {
        name: {"periods": ranges} for name, ranges in TARIFF["seasons"]["Year"]["tou_periods"].items()}}},
    "energy_charges": {"ALL": {"rates": {"ALL": 0}},
                       "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.60, "PARTIAL_PEAK": 0.44}}},
    "sell_tariff": {"energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                       "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.02, "PARTIAL_PEAK": 0.0}}}},
}


# -- pure functions -----------------------------------------------------------

@pytest.mark.parametrize(("hour", "period", "buy", "sell"), [
    (12, "OFF_PEAK", 0.0, 0.0),
    (17, "ON_PEAK", 0.583, 0.02),
    (1, "PARTIAL_PEAK", 0.44, 0.0),   # over midnight
    (15, "PARTIAL_PEAK", 0.44, 0.0),
])
def test_current_period_and_rates(hour, period, buy, sell) -> None:
    now = datetime(2026, 11, 2, hour, 30)
    got = tariff.current(tariff.normalize(TARIFF), now)
    assert got == {"season": "Year", "period": period, "buy_rate": buy,
                   "sell_season": "Year", "sell_period": period, "sell_rate": sell}


def test_v2_normalises_like_v1() -> None:
    v1, v2 = tariff.normalize(TARIFF), tariff.normalize(V2)
    assert v2["seasons"] == v1["seasons"]
    assert v2["buy"]["Year"]["ON_PEAK"] == 0.60 and v1["buy"]["Year"]["ON_PEAK"] == 0.583
    assert not tariff.same_rates(v1, v2)
    assert tariff.same_rates(v2, tariff.normalize(copy.deepcopy(V2)))
    assert not tariff.same_rates(v1, None)


def test_seasons_weekdays_and_edge_cases() -> None:
    summer = {"fromMonth": 12, "toMonth": 2, "fromDay": 1, "toDay": 28, "tou_periods": {
        "ON_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 4, "fromHour": 16, "toHour": 21}]}}
    winter = {"fromMonth": 3, "toMonth": 11, "fromDay": 1, "toDay": 30, "tou_periods": {
        "ALL_DAY": [{"fromDayOfWeek": 5, "toDayOfWeek": 1, "fromHour": 0, "toHour": 0}]}}
    norm = tariff.normalize({"code": "X", "seasons": {"Summer": summer, "Winter": winter},
                             "energy_charges": {"Summer": {"ON_PEAK": 0.5}, "Winter": {"ALL": 0.3}}})
    assert norm["name"] == "X"
    # 7 Jan 2026 is a Wednesday: summer (wraps the new year), weekday peak.
    assert tariff.current(norm, datetime(2026, 1, 7, 17))["buy_rate"] == 0.5
    # 10 Jan 2026 is a Saturday: no weekend peak in summer -> no period, no rate.
    assert tariff.current(norm, datetime(2026, 1, 10, 17))["period"] is None
    # Winter Sunday: weekend range wraps Sat..Mon, the whole day.
    got = tariff.current(norm, datetime(2026, 6, 7, 3))
    assert got["season"] == "Winter" and got["period"] == "ALL_DAY" and got["buy_rate"] == 0.3
    # Winter Wednesday: outside the Sat..Mon range.
    assert tariff.current(norm, datetime(2026, 6, 10, 3))["period"] is None
    # One season without dates: used for any day.
    flat = tariff.normalize({"energy_charges": {"Only": {"ALL": 0.25}}})
    assert tariff.current(flat, datetime(2026, 6, 7, 3))["buy_rate"] == 0.25
    assert tariff.current(None, datetime(2026, 6, 7, 3))["buy_rate"] is None
    assert tariff.normalize({}) is None and tariff.normalize("x") is None
    odd = tariff.normalize({"seasons": {"S": "bad"}, "energy_charges": {"S": "bad", "T": {"P": True}}})
    assert odd["seasons"] == {} and odd["buy"] == {"T": {}}


@pytest.mark.parametrize(("payload", "message"), [
    ("nope", "must be an object"),
    (TARIFF, "format get_tariff returns"),
    ({"optimization_strategy": "economics"}, "tariff_content_v2 is missing"),
    ({"tariff_content_v2": []}, "must be an object"),
    ({"tariff_content_v2": {"seasons": {}}}, "seasons must be a non-empty object"),
    ({"tariff_content_v2": {"seasons": {"Y": {}}, "energy_charges": {"Y": {"ON_PEAK": 1}}}},
     "needs a \"rates\" object"),
])
def test_validate_write_rejects(payload, message) -> None:
    assert any(message in e for e in tariff.validate_write(payload))


def test_validate_write_accepts_v2() -> None:
    assert tariff.validate_write({"tariff_content_v2": V2}) == []
    assert tariff.check_write({"tariff_content_v2": V2}) == []


def test_validate_write_accepts_empty_seasons() -> None:
    """Tesla accepts an empty season written as {} (zero fields left out)."""
    content = copy.deepcopy(V2)
    content["seasons"]["Winter"] = {}
    content["energy_charges"]["Winter"] = {}
    content["seasons"]["Spring"] = {"fromMonth": 3, "toMonth": 5, "fromDay": 1, "toDay": 31}  # no tou_periods
    assert tariff.validate_write({"tariff_content_v2": content}) == []
    assert "season Winter has no months, so Tesla treats it as inactive" in tariff.check_write(
        {"tariff_content_v2": content})
    # Still refused: the wrong type, and a non-empty entry without "rates" or with bad "tou_periods".
    for bad in ({"seasons": {**content["seasons"], "W": []}},
                {"seasons": {**content["seasons"], "W": {"tou_periods": []}}},
                {"energy_charges": {**content["energy_charges"], "W": {"ON_PEAK": 1}}}):
        assert tariff.validate_write({"tariff_content_v2": {**content, **bad}})


def test_validate_write_only_sends_the_tariff() -> None:
    errors = tariff.validate_write({"tariff_content_v2": V2, "optimization_strategy": "economics"})
    assert errors == ["only tariff_content_v2 can be sent; remove optimization_strategy"]


def test_validate_write_refuses_the_read_layout_inside_v2() -> None:
    """get_tariff's layout placed inside tariff_content_v2 (#52): Tesla answers
    "Unable to read tou settings payload", so the dry run has to refuse it."""
    ranges = [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 0, "toHour": 6}]
    seasons = {"Summer": {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31,
                          "tou_periods": {"OFF_PEAK": ranges, "ON_PEAK": {"periods": ranges}, "NONE": {}}},
               "Winter": {"tou_periods": {}}}
    charges = {"ALL": {"rates": {"ALL": 0}}, "Summer": {"rates": {"OFF_PEAK": 0.07, "ON_PEAK": 0.37}}, "Winter": {}}
    demand = {"ALL": {"ALL": 0}, "Summer": {}, "Winter": {}}
    content = {"seasons": seasons, "energy_charges": charges, "demand_charges": demand,
               "sell_tariff": {"seasons": {"Summer": {"tou_periods": {"OFF_PEAK": ranges, "ON_PEAK": {"periods": 1}}}},
                               "energy_charges": {"Summer": {"OFF_PEAK": 0.15}}, "demand_charges": demand}}
    errors = tariff.validate_write({"tariff_content_v2": content})
    assert errors == [
        "tariff_content_v2.seasons.Summer.tou_periods: write OFF_PEAK as {\"periods\": [...]}; a list on its own "
        "is the format get_tariff returns (see docs/tesla-tariff.md)",
        "tariff_content_v2.sell_tariff.energy_charges.Summer needs a \"rates\" object",
        "tariff_content_v2.sell_tariff.seasons.Summer.tou_periods: write OFF_PEAK, ON_PEAK as {\"periods\": [...]}; "
        "a list on its own is the format get_tariff returns (see docs/tesla-tariff.md)",
    ]
    # The periods put right: accepted, and the dry run points at the demand charges.
    seasons["Summer"]["tou_periods"]["OFF_PEAK"] = {"periods": ranges}
    content["sell_tariff"] = {"seasons": "odd", "energy_charges": [], "demand_charges": demand}
    assert tariff.validate_write({"tariff_content_v2": content}) == []
    warnings = tariff.check_write({"tariff_content_v2": content})
    for name in ("demand_charges", "sell_tariff.demand_charges"):
        assert f"{name} is in the format get_tariff returns; a write doesn't need it, so leave it out" in warnings
    # In the write layout, or empty, they pass without a word.
    content["demand_charges"] = {"ALL": {"rates": {"ALL": 0}}, "Summer": {}}
    del content["sell_tariff"]
    assert not any("demand_charges" in w for w in tariff.check_write({"tariff_content_v2": content}))


# -- Tesla leaves zero-valued fields out ---------------------------------------

def test_missing_fields_are_zero() -> None:
    """A range ending on Monday arrives without toDayOfWeek; an empty season
    without its months. Neither may stretch to the whole week or year."""
    read = {"seasons": {
        "Winter": {"tou_periods": {}},  # all zeros left out: inactive
        "Year": {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31, "tou_periods": {
            "ON_PEAK": [{"fromHour": 16, "toHour": 21}],  # Monday only
            "OFF_PEAK": [{"fromDayOfWeek": 1, "toDayOfWeek": 6, "fromHour": 16, "toHour": 21}],
            "SHOULDER": [{"toDayOfWeek": 6, "fromHour": 21, "toHour": 16}],
        }}},
        "energy_charges": {"Year": {"ON_PEAK": 0.5, "SHOULDER": 0.3}},  # OFF_PEAK free: left out
        "sell_tariff": {"energy_charges": {"Year": {"ON_PEAK": 0.1}}}}
    norm = tariff.normalize(read)
    # 3 Nov 2026 is a Tuesday: off-peak, free (no rate given).
    assert tariff.current(norm, datetime(2026, 11, 3, 17)) == {
        "season": "Year", "period": "OFF_PEAK", "buy_rate": 0.0,
        "sell_season": "Year", "sell_period": "OFF_PEAK", "sell_rate": 0.0}
    # 2 Nov 2026 is a Monday: peak.
    assert tariff.current(norm, datetime(2026, 11, 2, 17))["buy_rate"] == 0.5
    warnings = tariff.check_write({"tariff_content_v2": read})
    assert "season Winter has no months, so Tesla treats it as inactive" in warnings
    assert not [w for w in warnings if "no period" in w or "more than one" in w]


def test_same_rates_allows_for_teslas_changes() -> None:
    wanted = tariff.normalize({"energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                                  "S": {"rates": {"A": -0.05, "B": 0.10, "C": 0.0}}},
                               "sell_tariff": {"energy_charges": {"S": {"rates": {"A": 0.02, "B": 0.15}}}}})
    # Tesla drops ALL: 0 and the free C, raises A to 0 and then to its sell
    # rate, and B's buy rate to its sell rate.
    stored = tariff.normalize({"energy_charges": {"S": {"A": 0.02, "B": 0.15}},
                               "sell_tariff": {"energy_charges": {"S": {"A": 0.02, "B": 0.15}}}})
    assert tariff.same_rates(wanted, stored)
    other = tariff.normalize({"energy_charges": {"S": {"A": 0.02, "B": 0.16}},
                              "sell_tariff": {"energy_charges": {"S": {"A": 0.02, "B": 0.15}}}})
    assert not tariff.same_rates(wanted, other)


def _write(**content) -> dict:
    return {"tariff_content_v2": content}


YEAR = {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31}
ALL_WEEK = {"fromDayOfWeek": 0, "toDayOfWeek": 6}


def test_check_write_warnings() -> None:
    warnings = tariff.check_write(_write(
        seasons={
            "Summer": {"fromMonth": 1, "toMonth": 6, "fromDay": 1, "toDay": 30, "tou_periods": {
                "A": {"periods": [{**ALL_WEEK, "fromHour": 0, "toHour": 12}]},
                "B": {"periods": [{"fromDayOfWeek": 0, "toDayOfWeek": 4, "fromHour": 10, "toHour": 20}]}}},
            "Late": {"fromMonth": 6, "toMonth": 9, "fromDay": 1, "toDay": 30, "tou_periods": {}}},
        energy_charges={"Summer": {"rates": {"A": -0.05, "C": 0.3}}, "Gone": {"rates": {"X": 1}}},
        sell_tariff={"energy_charges": {"Summer": {"rates": {"A": 0.1}}}}))
    expected = [
        "buy rate Summer.A is negative (-0.05); Tesla stores 0",
        "sell rate Summer.A (0.1) is above the buy rate (-0.05); Tesla raises the buy rate to match",
        "buy prices for season Gone, which isn't in seasons",
        "Summer.C has a buy price but no time periods",
        "Summer.B has time periods but no buy price (Tesla uses 0)",
        "1 Jun-30 Jun is in more than one season (Summer, Late)",
        "1 Oct-31 Dec is in no season",
        "Summer: Monday 20:00-24:00 is in no period",
        "... and 2 more gaps",
        "Summer: Monday 10:00-12:00 is in more than one period (A, B)",
    ]
    for line in expected:
        assert line in warnings, line
    assert "no sell_tariff, so no feed-in rates are sent" in tariff.check_write(_write(
        seasons={"Y": {**YEAR, "tou_periods": {"ALL": {"periods": [ALL_WEEK]}}}},
        energy_charges={"Y": {"rates": {"ALL": 0.3}}}))


# -- option, sensor and actions ----------------------------------------------

async def _setup(hass: HomeAssistant, data: dict, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=data, options=options or {}, title="Powerwall")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _eid(hass: HomeAssistant) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{DIN}_tesla_tariff")


async def _call(hass: HomeAssistant, service: str, **data):
    return await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=True)


async def test_option_off_no_sensor_and_actions_refuse(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**V1R, **ACCOUNT})
    assert _eid(hass) is None
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_tariff")


async def test_option_needs_a_cloud_backup(hass: HomeAssistant, fake_powerwall) -> None:
    """Without a cloud backup the option has no effect."""
    entry = await _setup(hass, V1R, {"tesla_tariff": True})
    assert entry.runtime_data.coordinator.tariff_enabled is False
    assert _eid(hass) is None


async def test_sensor_and_get_tariff(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    state = hass.states.get(_eid(hass))
    assert state.state == "ZeroHero"
    assert state.attributes["utility"] == "GloBird"
    assert state.attributes["season"] == "Year"
    assert state.attributes["backend"] == "Owner API"
    assert state.attributes["tariff"]["code"] == "GB-ZH"
    from custom_components.tesla_tedapi.sensor import TeslaTariffSensor  # noqa: PLC0415
    assert "tariff" in TeslaTariffSensor._unrecorded_attributes

    resp = await _call(hass, "get_tariff")
    assert resp["backend"] == "Owner API" and resp["tariff"]["name"] == "ZeroHero"


async def test_set_tariff_dry_run_and_validation(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2})
    assert resp == {"dry_run": True, "would_send": {"tariff_content_v2": V2}, "backend": "Owner API",
                    "warnings": [], "unchanged": False}
    assert not [w for w in cloud(fake_powerwall).writes if w[0] == "tariff"]
    with pytest.raises(ServiceValidationError):
        await _call(hass, "set_tariff", tou_settings=TARIFF, dry_run=False)


async def test_set_tariff_writes_and_confirms(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp == {"dry_run": False, "backend": "Owner API", "confirmed": True, "status": "confirmed",
                    "warnings": []}
    assert ("tariff", {"tariff_content_v2": V2}) in cloud(fake_powerwall).writes
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass)).attributes["tariff"]["energy_charges"]["Year"]["rates"]["ON_PEAK"] == 0.60
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"tariff_write_{entry.entry_id}") is None


def _overdue(coordinator, minutes: float = 36) -> None:
    """Make the pending writes look `minutes` older, and the check due."""
    coordinator._tariff_pending = [(t - minutes * 60, r) for t, r in coordinator._tariff_pending]
    coordinator._tariff_check_at = 0


def _with_periods(base: dict, periods: dict) -> dict:
    out = copy.deepcopy(base)
    out["seasons"]["Year"]["tou_periods"] = periods
    return out


# TARIFF's periods with ON_PEAK an hour later (17:00-24:00): the same rates.
MOVED = {
    "OFF_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 11, "toHour": 14}],
    "ON_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 17, "toHour": 0}],
    "PARTIAL_PEAK": [{"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 0, "toHour": 11},
                     {"fromDayOfWeek": 0, "toDayOfWeek": 6, "fromHour": 14, "toHour": 17}],
}


def test_same_tariff_ignores_how_tesla_lays_out_the_times() -> None:
    """Ranges split, reordered, with zero fields left out, and a season with
    no dates: the same tariff."""
    relaid = _with_periods(TARIFF, {
        "PARTIAL_PEAK": [{"toDayOfWeek": 6, "fromHour": 14, "toHour": 16},
                         {"toDayOfWeek": 6, "fromHour": 0, "toHour": 11},
                         {"toDayOfWeek": 6, "fromHour": 23}],
        "ON_PEAK": [{"toDayOfWeek": 6, "fromHour": 16, "toHour": 23}],
        "OFF_PEAK": [{"toDayOfWeek": 6, "fromHour": 11, "toHour": 14}],
    })
    relaid["seasons"]["Unused"] = {"tou_periods": {}}
    assert tariff.same_tariff(tariff.normalize(TARIFF), tariff.normalize(relaid))
    # The write format of the same tariff.
    same = {**V2, "energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                     "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.583, "PARTIAL_PEAK": 0.44}}}}
    assert tariff.same_tariff(tariff.normalize(TARIFF), tariff.normalize(same))
    assert not tariff.same_tariff(None, tariff.normalize(TARIFF))
    # A range from a time to the same time is the whole day.
    whole_day = _with_periods(TARIFF, {"ON_PEAK": [{"toDayOfWeek": 6}]})
    halves = _with_periods(TARIFF, {"ON_PEAK": [{"toDayOfWeek": 6, "toHour": 12}, {"toDayOfWeek": 6, "fromHour": 12}]})
    assert tariff.same_tariff(tariff.normalize(whole_day), tariff.normalize(halves))


def test_same_tariff_sees_periods_at_other_times() -> None:
    """The same rates in periods moved to other hours, or other days, are a
    different tariff (same_rates alone didn't see it)."""
    norm = tariff.normalize(TARIFF)
    moved = tariff.normalize(_with_periods(TARIFF, MOVED))
    assert tariff.same_rates(norm, moved) and not tariff.same_tariff(norm, moved)
    weekdays = copy.deepcopy(TARIFF)
    weekdays["seasons"]["Year"]["tou_periods"]["ON_PEAK"][0]["toDayOfWeek"] = 4
    assert not tariff.same_tariff(norm, tariff.normalize(weekdays))
    # Another season's dates.
    summer = copy.deepcopy(TARIFF)
    summer["seasons"]["Year"]["toMonth"] = 6
    assert not tariff.same_tariff(norm, tariff.normalize(summer))


async def test_set_tariff_times_are_read_back(hass: HomeAssistant, fake_powerwall) -> None:
    """Tesla shows the rates sent but in periods at other times: not
    confirmed, and with only_if_changed new times are sent."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    pw = cloud(fake_powerwall)
    tariff_writes = lambda: [w for w in pw.writes if w[0] == "tariff"]  # noqa: E731
    fake_powerwall.tariff_applied = _with_periods(TARIFF, MOVED)
    same = {**V2, "energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                     "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.583, "PARTIAL_PEAK": 0.44}}}}
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": same}, dry_run=False)
    assert resp["status"] == "pending"
    _overdue(coordinator)
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"tariff_write_{entry.entry_id}") is not None
    # Tesla shows the moved times: the same rates at the old times are a change.
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": same}, dry_run=True)
    assert resp["unchanged"] is False
    moved_v2 = copy.deepcopy(same)
    moved_v2["seasons"]["Year"]["tou_periods"] = {name: {"periods": ranges} for name, ranges in MOVED.items()}
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": moved_v2}, dry_run=True)
    assert resp["unchanged"] is True
    writes = len(tariff_writes())
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": same}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] != "unchanged" and len(tariff_writes()) == writes + 1


async def test_set_tariff_mismatch_raises_repair(hass: HomeAssistant, fake_powerwall) -> None:
    """Owner API: a write it doesn't show yet is pending; the repair comes
    only if the next tariff read still shows other rates."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    fake_powerwall.tariff_applied = TARIFF  # Tesla keeps the old rates
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["confirmed"] is False and resp["status"] == "pending"
    issue_id = f"tariff_write_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    # Checked again in 35 minutes (the 6-hourly read keeps its own time).
    assert coordinator._tariff_check_at - time.monotonic() == pytest.approx(35 * 60, abs=5)
    _overdue(coordinator)
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    # A later write that matches clears it.
    fake_powerwall.tariff_applied = None
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["confirmed"] is True
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_set_tariff_refused_and_read_failures(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    fake_powerwall.tariff_writes_ok = False
    with pytest.raises(HomeAssistantError):
        await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    fake_powerwall.cloud_reads_fail = True
    with pytest.raises(HomeAssistantError):
        await _call(hass, "get_tariff")


async def test_write_ok_but_read_back_fails(hass: HomeAssistant, fake_powerwall) -> None:
    """Accepted but unreadable afterwards: not confirmed, repair raised."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    pw = cloud(fake_powerwall)
    original = pw.set_tariff

    def write_then_break(tou, jsonformat=False):
        result = original(tou)
        fake_powerwall.cloud_reads_fail = True
        return result

    pw.set_tariff = write_then_break
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["confirmed"] is False and resp["status"] == "pending"
    issue_id = f"tariff_write_{entry.entry_id}"
    coordinator = entry.runtime_data.coordinator
    # Still unreadable at the next check: stays pending, no repair.
    coordinator._tariff_at = None
    await coordinator.async_refresh()
    assert coordinator._tariff_pending and ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    # Readable again and showing the write: confirmed.
    fake_powerwall.cloud_reads_fail = False
    coordinator._tariff_at = None
    await coordinator.async_refresh()
    assert coordinator._tariff_wanted is None and not coordinator._tariff_pending
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_read_back_waits_for_tesla(hass: HomeAssistant, fake_powerwall) -> None:
    """Tesla shows the new tariff only on a later read-back: confirmed."""
    from unittest.mock import patch  # noqa: PLC0415

    await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    pw = cloud(fake_powerwall)
    reads = {"n": 0}
    original = pw.get_tariff

    def slow(force=False):
        reads["n"] += 1
        return copy.deepcopy(TARIFF) if reads["n"] < 3 else original(force)

    pw.get_tariff = slow
    with patch("custom_components.tesla_tedapi.coordinator.TARIFF_READBACK_WAITS", (0, 0, 0, 0)):
        resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["status"] == "confirmed" and reads["n"] == 3


async def test_dry_run_lists_warnings(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    odd = copy.deepcopy(V2)
    odd["energy_charges"]["Year"]["rates"]["OFF_PEAK"] = -0.05
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": odd})
    assert resp["dry_run"] is True and any("negative" in w for w in resp["warnings"])


async def test_periodic_read_failure_keeps_last_value(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    fake_powerwall.cloud_reads_fail = True
    coordinator._tariff_at = None  # due now
    await coordinator.async_refresh()
    assert hass.states.get(_eid(hass)).state == "ZeroHero"


async def test_sensor_without_name_and_unreadable_tariff(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    coordinator.tariff = {"seasons": {}}  # a tariff with no name
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass)).state == "unknown"
    coordinator.tariff = "garbage"
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert "utility" not in hass.states.get(_eid(hass)).attributes


async def test_cloud_errors_on_read_and_write(hass: HomeAssistant, fake_powerwall) -> None:
    """A client error on read or write is collected and reported; a cloud
    timeout on write stops at once (it may still have been applied)."""
    from unittest.mock import patch  # noqa: PLC0415

    from custom_components.tesla_tedapi.fleet import FleetTimeout  # noqa: PLC0415

    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    client = coordinator.backends[0].get_client()
    with patch.object(type(client), "get_tariff", side_effect=RuntimeError("boom")), \
            pytest.raises(HomeAssistantError, match="boom"):
        await _call(hass, "get_tariff")
    with patch.object(type(client), "set_tariff", side_effect=RuntimeError("bad")), \
            pytest.raises(HomeAssistantError, match="bad"):
        await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    with patch.object(type(client), "set_tariff", side_effect=FleetTimeout("slow")), \
            pytest.raises(HomeAssistantError):
        await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)


async def test_no_cloud_backup_refuses(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    with pytest.raises(HomeAssistantError):
        await entry.runtime_data.coordinator.async_read_tariff()


@pytest.mark.parametrize(("data", "offered"), [({**V1R, **ACCOUNT}, True), (V1R, False)])
async def test_option_offered_only_with_cloud(hass: HomeAssistant, fake_powerwall, data, offered) -> None:
    entry = await _setup(hass, data)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    advanced = result["data_schema"].schema["advanced" if offered else "advanced_no_cloud"].schema.schema
    assert ("tesla_tariff" in advanced) is offered


def test_check_write_with_only_empty_seasons() -> None:
    warnings = tariff.check_write(_write(seasons={"Winter": {"tou_periods": {}}},
                                         energy_charges={"ALL": {"rates": {"ALL": 0.3}}},
                                         sell_tariff={"energy_charges": {}}))
    assert warnings == ["season Winter has no months, so Tesla treats it as inactive"]


async def test_read_back_errors_leave_it_pending(hass: HomeAssistant, fake_powerwall) -> None:
    from unittest.mock import patch  # noqa: PLC0415

    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    client = entry.runtime_data.coordinator.backends[0].get_client()
    with patch.object(type(client), "get_tariff", side_effect=RuntimeError("busy")):
        resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["status"] == "pending"


async def test_read_back_runs_get_client_off_the_event_loop(hass: HomeAssistant, fake_powerwall) -> None:
    """get_client can log in or renew the token (network I/O): the read-back
    must run it in the executor, never on the event loop."""
    import threading  # noqa: PLC0415

    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    backend = entry.runtime_data.coordinator.backends[0]
    original = backend.get_client
    threads: list[str] = []

    def recording():
        threads.append(threading.current_thread().name)
        return original()

    backend.get_client = recording
    loop_thread = threading.current_thread().name
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert resp["status"] == "confirmed"
    assert threads and loop_thread not in threads



V2_LOW = {**V2, "energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                   "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.40, "PARTIAL_PEAK": 0.30}}}}


async def test_read_back_modes(hass: HomeAssistant, fake_powerwall) -> None:
    """once: one read; none: no read, pending until the next tariff read."""
    from unittest.mock import patch  # noqa: PLC0415

    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    client = coordinator.backends[0].get_client()
    reads = []
    original = type(client).get_tariff

    def counting(self):
        reads.append(1)
        return original(self)

    with patch.object(type(client), "get_tariff", counting), \
            patch("custom_components.tesla_tedapi.coordinator.TARIFF_READBACK_ONCE_SECONDS", 0):
        resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False,
                           read_back="once")
        assert resp["status"] == "confirmed" and len(reads) == 1
        resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2_LOW}, dry_run=False,
                           read_back="none")
        assert resp["status"] == "pending" and len(reads) == 1
    with pytest.raises(Exception):  # noqa: B017 - schema
        await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, read_back="twice")


async def test_only_if_changed(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    pw = cloud(fake_powerwall)
    tariff_writes = lambda: [w for w in pw.writes if w[0] == "tariff"]  # noqa: E731
    # Tesla already shows these rates (the TARIFF it starts with, in write form).
    same = {**V2, "energy_charges": {"ALL": {"rates": {"ALL": 0}},
                                     "Year": {"rates": {"OFF_PEAK": 0.0, "ON_PEAK": 0.583, "PARTIAL_PEAK": 0.44}}}}
    dry = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": same})
    assert dry["unchanged"] is True
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": same}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] == "unchanged" and not tariff_writes()
    # New rates are sent; the same ones again aren't (the last sent), even
    # while Tesla doesn't show them yet.
    fake_powerwall.tariff_applied = TARIFF
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] == "pending" and len(tariff_writes()) == 1
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] == "unchanged" and len(tariff_writes()) == 1
    # Without the option it's sent anyway.
    await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    assert len(tariff_writes()) == 2
    assert entry.runtime_data.coordinator._tariff_pending


async def test_only_if_changed_sends_again_after_a_mismatch(hass: HomeAssistant, fake_powerwall) -> None:
    """Rates Tesla never showed (the repair) are not skipped as already sent:
    the next only_if_changed call sends them again."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    pw = cloud(fake_powerwall)
    tariff_writes = lambda: [w for w in pw.writes if w[0] == "tariff"]  # noqa: E731
    fake_powerwall.tariff_applied = TARIFF  # Tesla keeps showing the old rates
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] == "pending" and len(tariff_writes()) == 1
    _overdue(coordinator)
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"tariff_write_{entry.entry_id}") is not None
    assert coordinator._tariff_last_sent is None
    resp = await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False,
                       only_if_changed=True)
    assert resp["status"] == "pending" and len(tariff_writes()) == 2


async def test_new_writes_dont_postpone_the_pending_check(hass: HomeAssistant, fake_powerwall) -> None:
    """Owner API, a write every 30 minutes: the check stays 35 minutes after
    the oldest unconfirmed write; Tesla showing an earlier write of ours
    counts as catching up; the repair only for an overdue write it never shows."""
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    issue_id = f"tariff_write_{entry.entry_id}"
    fake_powerwall.tariff_applied = TARIFF  # Tesla shows nothing new yet
    await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    first_check = coordinator._tariff_check_at
    _overdue(coordinator, minutes=30)  # the first write is 30 minutes old...
    coordinator._tariff_check_at = first_check - 30 * 60
    await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2_LOW}, dry_run=False)
    assert len(coordinator._tariff_pending) == 2
    assert coordinator._tariff_check_at == pytest.approx(first_check - 30 * 60)  # ...not moved
    six_hourly = coordinator._tariff_at
    # The check: Tesla now shows the first write (catching up): no repair,
    # and the second is checked 35 minutes after it was sent.
    from custom_components.tesla_tedapi.tariff import normalize  # noqa: PLC0415
    fake_powerwall.tariff_applied = None
    fake_powerwall.tariff = copy.deepcopy(V2)
    _overdue(coordinator, minutes=6)
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert [normalize(V2_LOW)] == [r for _, r in coordinator._tariff_pending]
    assert coordinator._tariff_check_at > time.monotonic()
    assert coordinator._tariff_at != six_hourly  # the read counts as the periodic one
    # Overdue and still not shown: the repair.
    _overdue(coordinator)
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert coordinator._tariff_pending == [] and coordinator._tariff_check_at is None
    # It clears once Tesla shows the last rates sent.
    fake_powerwall.tariff = copy.deepcopy(V2_LOW)
    coordinator._tariff_at = None
    await coordinator.async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_pending_check_read_failure_retries_later(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT}, {"tesla_tariff": True})
    coordinator = entry.runtime_data.coordinator
    fake_powerwall.tariff_applied = TARIFF
    await _call(hass, "set_tariff", tou_settings={"tariff_content_v2": V2}, dry_run=False)
    _overdue(coordinator)
    fake_powerwall.cloud_reads_fail = True
    await coordinator.async_refresh()
    assert coordinator._tariff_check_at - time.monotonic() == pytest.approx(TARIFF_PENDING_SECONDS, abs=5)
    assert coordinator._tariff_pending


# 2.8.1 (#31): a US tariff written in the Tesla app, in Tesla's read format.
# Buy rates have a summer and a winter season; the flat 6-cent feed-in price
# sits in the sell tariff's own year-round season. Both sides carry Tesla's
# "ALL": {"ALL": 0} placeholder, which the sell side fell back to (reading $0)
# while it looked for the buy side's "Winter".
_HOURS = {"fromDayOfWeek": 0, "toDayOfWeek": 6}
US_TARIFF = {
    "name": "Custom", "currency": "USD",
    "energy_charges": {"ALL": {"ALL": 0}, "Summer": {"ON_PEAK": 0.45, "OFF_PEAK": 0.30},
                       "Winter": {"ON_PEAK": 0.40, "OFF_PEAK": 0.28}},
    "seasons": {
        "Summer": {"fromMonth": 6, "toMonth": 9, "fromDay": 1, "toDay": 30, "tou_periods": {
            "ON_PEAK": [{**_HOURS, "fromHour": 16, "toHour": 21}],
            "OFF_PEAK": [{**_HOURS, "fromHour": 21, "toHour": 16}]}},
        "Winter": {"fromMonth": 10, "toMonth": 5, "fromDay": 1, "toDay": 31, "tou_periods": {
            "ON_PEAK": [{**_HOURS, "fromHour": 16, "toHour": 21}],
            "OFF_PEAK": [{**_HOURS, "fromHour": 21, "toHour": 16}]}}},
    "sell_tariff": {
        "energy_charges": {"ALL": {"ALL": 0}, "Year": {"ALL_DAY": 0.06}},
        "seasons": {"Year": {"fromMonth": 1, "toMonth": 12, "fromDay": 1, "toDay": 31, "tou_periods": {
            "ALL_DAY": [{**_HOURS, "fromHour": 0, "toHour": 0}]}}}},
}


@pytest.mark.parametrize(("hour", "period", "buy"), [(18, "ON_PEAK", 0.40), (10, "OFF_PEAK", 0.28)])
def test_sell_side_uses_its_own_seasons(hour, period, buy) -> None:
    got = tariff.current(tariff.normalize(US_TARIFF), datetime(2026, 11, 19, hour))
    assert got == {"season": "Winter", "period": period, "buy_rate": buy,
                   "sell_season": "Year", "sell_period": "ALL_DAY", "sell_rate": 0.06}


def test_sell_schedule_uses_its_own_seasons() -> None:
    tz = ZoneInfo("America/Los_Angeles")
    items = tariff.schedule(tariff.normalize(US_TARIFF), datetime(2026, 11, 19, tzinfo=tz),
                            datetime(2026, 11, 20, tzinfo=tz))
    assert {item["sell_rate"] for item in items} == {0.06}
    assert {item["sell_period"] for item in items} == {"ALL_DAY"}
    assert [(item["start"].hour, item["period"], item["buy_rate"]) for item in items] == [
        (0, "OFF_PEAK", 0.28), (16, "ON_PEAK", 0.40), (21, "OFF_PEAK", 0.28)]


def test_sell_tariff_without_seasons_follows_the_buy_side() -> None:
    plain = copy.deepcopy(US_TARIFF)
    plain["sell_tariff"] = {"energy_charges": {"Winter": {"ON_PEAK": 0.10, "OFF_PEAK": 0.05}}}
    norm = tariff.normalize(plain)
    assert norm["sell_seasons"] == {}
    got = tariff.current(norm, datetime(2026, 11, 19, 18))
    assert (got["sell_season"], got["sell_period"], got["sell_rate"]) == ("Winter", "ON_PEAK", 0.10)


# 2.8.2 (#31): the largest shape seen, a PG&E NEM 3.0 tariff. The buy side has
# Summer (Jun-Sep) and Winter (Oct-May); the sell side has one season per month,
# each with an hourly export price for weekdays and for weekends (48 periods).
# Generated here; the prices follow a formula so every hour is different.
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def nem3_price(month: int, hour: int, weekend: bool) -> float:
    return round(0.02 + month * 0.01 + hour * 0.001 + (0.0005 if weekend else 0), 4)


def _nem3() -> dict:
    def buy_season(from_month: int, to_month: int, to_day: int) -> dict:
        return {"fromMonth": from_month, "toMonth": to_month, "fromDay": 1, "toDay": to_day, "tou_periods": {
            "OFF_PEAK": [{**_HOURS, "fromHour": 0, "toHour": 15}],
            "PARTIAL_PEAK": [{**_HOURS, "fromHour": 15, "toHour": 16}, {**_HOURS, "fromHour": 21, "toHour": 0}],
            "ON_PEAK": [{**_HOURS, "fromHour": 16, "toHour": 21}]}}

    sell_seasons, sell_charges = {}, {"ALL": {"ALL": 0}}
    for month, (name, days) in enumerate(zip(_MONTHS, _MONTH_DAYS, strict=True), start=1):
        periods, rates = {}, {}
        for hour in range(24):
            for weekend, (first, last) in ((False, (0, 4)), (True, (5, 6))):
                key = f"hour_{hour}_{'weekend' if weekend else 'weekday'}"
                periods[key] = [{"fromDayOfWeek": first, "toDayOfWeek": last,
                                 "fromHour": hour, "toHour": (hour + 1) % 24}]
                rates[key] = nem3_price(month, hour, weekend)
        sell_seasons[name] = {"fromMonth": month, "toMonth": month, "fromDay": 1, "toDay": days,
                              "tou_periods": periods}
        sell_charges[name] = rates
    return {
        "name": "Residential Time-Of-Use - NEM 3.0", "currency": "USD",
        "demand_charges": {"ALL": {"ALL": 0}, "Summer": {}, "Winter": {}},
        "energy_charges": {"Summer": {"OFF_PEAK": 0.36, "PARTIAL_PEAK": 0.42, "ON_PEAK": 0.58},
                           "Winter": {"OFF_PEAK": 0.31, "PARTIAL_PEAK": 0.33, "ON_PEAK": 0.35}},
        "seasons": {"Summer": buy_season(6, 9, 30), "Winter": buy_season(10, 5, 31)},
        "sell_tariff": {"demand_charges": {"ALL": {"ALL": 0}}, "energy_charges": sell_charges,
                        "seasons": sell_seasons},
    }


NEM3_TARIFF = _nem3()


@pytest.mark.parametrize(("when", "sell_season", "sell_period", "rate"), [
    (datetime(2026, 11, 19, 9, 30), "November", "hour_9_weekday", nem3_price(11, 9, False)),    # Thursday
    (datetime(2026, 11, 21, 12, 0), "November", "hour_12_weekend", nem3_price(11, 12, True)),   # Saturday
    (datetime(2026, 11, 30, 23, 30), "November", "hour_23_weekday", nem3_price(11, 23, False)),  # Monday
    (datetime(2026, 12, 1, 0, 30), "December", "hour_0_weekday", nem3_price(12, 0, False)),     # into December
    (datetime(2026, 7, 15, 17, 0), "July", "hour_17_weekday", nem3_price(7, 17, False)),
])
def test_nem3_hourly_export_prices(when, sell_season, sell_period, rate) -> None:
    got = tariff.current(tariff.normalize(NEM3_TARIFF), when)
    assert (got["sell_season"], got["sell_period"], got["sell_rate"]) == (sell_season, sell_period, rate)
    assert got["season"] == ("Summer" if when.month in (6, 7, 8, 9) else "Winter")
    assert got["buy_rate"] is not None and got["buy_rate"] > 0.3


def test_nem3_schedule_has_an_hourly_export_price() -> None:
    tz = ZoneInfo("America/Los_Angeles")
    norm = tariff.normalize(NEM3_TARIFF)
    day = datetime(2026, 11, 19, tzinfo=tz)  # a Thursday
    items = tariff.schedule(norm, day, day + timedelta(days=1))
    assert [(item["start"].hour, item["sell_rate"]) for item in items] == [
        (hour, nem3_price(11, hour, False)) for hour in range(24)]
    # Friday into Saturday: the export price switches to the weekend one at midnight.
    friday = datetime(2026, 11, 20, 23, tzinfo=tz)
    over = tariff.schedule(norm, friday, friday + timedelta(hours=2))
    assert [(item["start"].hour, item["sell_period"], item["sell_rate"]) for item in over] == [
        (23, "hour_23_weekday", nem3_price(11, 23, False)), (0, "hour_0_weekend", nem3_price(11, 0, True))]


def test_same_tariff_on_tariffs_with_their_own_sell_seasons() -> None:
    """#31's tariffs (sell seasons of their own: one year-round, or one per
    month with hourly prices): re-laid they're the same; a sell season's
    dates or a sell period's hours moved, they aren't."""
    for original in (US_TARIFF, NEM3_TARIFF):
        norm = tariff.normalize(original)
        relaid = copy.deepcopy(original)
        sell = relaid["sell_tariff"]
        # Seasons and periods listed the other way round, zero fields dropped.
        sell["seasons"] = dict(reversed(list(sell["seasons"].items())))
        for season in sell["seasons"].values():
            season["tou_periods"] = {
                name: [{k: v for k, v in rng.items() if v} for rng in reversed(ranges)]
                for name, ranges in reversed(list(season["tou_periods"].items()))}
        relaid["seasons"] = dict(reversed(list(relaid["seasons"].items())))
        assert tariff.same_tariff(norm, tariff.normalize(relaid)), original["name"]

        moved = copy.deepcopy(original)
        first = next(iter(moved["sell_tariff"]["seasons"].values()))
        first["toDay"] = first["toDay"] - 1
        assert not tariff.same_tariff(norm, tariff.normalize(moved)), original["name"]
    # A sell period at other hours, the same rate.
    moved = copy.deepcopy(US_TARIFF)
    moved["sell_tariff"]["seasons"]["Year"]["tou_periods"]["ALL_DAY"] = [{**_HOURS, "fromHour": 6, "toHour": 18}]
    assert tariff.same_rates(tariff.normalize(US_TARIFF), tariff.normalize(moved))
    assert not tariff.same_tariff(tariff.normalize(US_TARIFF), tariff.normalize(moved))
