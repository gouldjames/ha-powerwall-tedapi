"""Alert tracking, problem sensor, events and repairs."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.tesla_tedapi.alerts import (
    PROBLEM_AFTER,
    SEVERITY_FAULT,
    SEVERITY_NOTICE,
    SEVERITY_STATUS,
    SEVERITY_WARNING,
    AlertTracker,
    CalibrationTracker,
    calibrating,
    describe,
    level,
    problem_after,
    summary,
)
from custom_components.tesla_tedapi.const import DOMAIN

from .conftest import DIN

V1R = {"connection_mode": "v1r", "host": "192.168.1.50", "rsa_key_path": "/tmp/key.pem", "gw_pwd": "ABCDE12345",
       "scan_interval": 30}


def test_describe() -> None:
    assert describe("SystemConnectedToGrid")[0] == SEVERITY_STATUS
    assert describe("BatteryFault")[0] == SEVERITY_FAULT
    assert describe("SomethingNew") == (SEVERITY_NOTICE, "SomethingNew")


def test_level_and_summary() -> None:
    assert level(["SystemConnectedToGrid", "BackfeedLimited"]) == "ok"
    assert level(["SystemConnectedToGrid", "EnergyAccumulatorIrrational"]) == "notice"
    assert level(["IslandChecksFailed", "BatteryFault"]) == "fault"
    assert summary([]) == "None"
    assert summary(["SystemConnectedToGrid", "PWS_a009_Rsd"]) == "Rapid shutdown active · Connected to the grid"
    long_text = summary([f"Unknown{i:03d}LongAlertName" for i in range(20)])
    assert len(long_text) <= 255 and long_text.endswith("…")


def test_tracker() -> None:
    t = AlertTracker()
    now = dt_util.utcnow()
    assert t.update(["SystemConnectedToGrid"], {}, now) == []  # baseline only
    changes = t.update(["SystemConnectedToGrid", "BatteryFault"], {"Powerwall 3": ["BatteryFault"]}, now)
    assert [(c.kind, c.name, c.sources) for c in changes] == [("raised", "BatteryFault", ["gateway", "Powerwall 3"])]
    assert t.details()[0]["alert"] == "BatteryFault"  # most severe first
    assert t.problems(now + timedelta(minutes=5)) == []
    assert t.problems(now + timedelta(minutes=10)) == ["BatteryFault"]
    changes = t.update(["SystemConnectedToGrid"], {}, now + timedelta(minutes=11))
    assert [(c.kind, c.name) for c in changes] == [("cleared", "BatteryFault")]
    assert t.problems(now + timedelta(minutes=11)) == []


def test_backup_check_failed_needs_30_minutes() -> None:
    """"Backup check failed" is routinely brief: it only becomes a Problem
    after 30 minutes, even with a shorter problem time configured."""
    t = AlertTracker()
    now = dt_util.utcnow()
    t.update(["SystemConnectedToGrid"], {}, now)
    t.update(["SystemConnectedToGrid", "IslandChecksFailed", "BatteryFault"], {}, now)
    assert t.problems(now + timedelta(minutes=10)) == ["BatteryFault"]
    assert t.problems(now + timedelta(minutes=29)) == ["BatteryFault"]
    assert t.problems(now + timedelta(minutes=30)) == ["BatteryFault", "IslandChecksFailed"]
    assert t.problems(now + timedelta(minutes=45), timedelta(minutes=60)) == []  # a longer option wins
    assert level(["IslandChecksFailed"]) == "warning"  # still shown as a warning meanwhile


async def test_brief_backup_check_failed_raises_no_repair(hass: HomeAssistant, fake_powerwall) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, title="Powerwall")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    fake_powerwall.alert_list = ["SystemConnectedToGrid", "IslandChecksFailed"]
    await coordinator.async_refresh()
    raised = coordinator.alerts.since["IslandChecksFailed"]
    issue_id = f"alert_{entry.entry_id}_IslandChecksFailed"
    registry = ir.async_get(hass)
    with patch("custom_components.tesla_tedapi.coordinator.dt_util.utcnow",
               return_value=raised + timedelta(minutes=12)):
        await coordinator.async_refresh()
    assert registry.async_get_issue(DOMAIN, issue_id) is None  # past the 10 min option, under 30
    with patch("custom_components.tesla_tedapi.coordinator.dt_util.utcnow",
               return_value=raised + timedelta(minutes=31)):
        await coordinator.async_refresh()
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.translation_placeholders["minutes"] == "30"


def _eid(hass: HomeAssistant, platform: str, key: str) -> str:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{DIN}_{key}")


async def test_alert_entities_and_repairs(hass: HomeAssistant, fake_powerwall, freezer) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    problem = _eid(hass, "binary_sensor", "alert_problem")
    event = _eid(hass, "event", "alert_event")
    assert hass.states.get(problem).state == "off"
    assert hass.states.get(_eid(hass, "sensor", "alert_level")).state == "ok"
    assert hass.states.get(_eid(hass, "sensor", "active_alerts")).state == "Connected to the grid"

    # A fault appears: an event, but not yet a problem
    fake_powerwall.alert_list = ["SystemConnectedToGrid", "BatteryFault"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    ev = hass.states.get(event)
    assert ev.attributes["event_type"] == "raised"
    assert ev.attributes["alert"] == "BatteryFault"
    assert ev.attributes["severity"] == SEVERITY_FAULT
    assert hass.states.get(problem).state == "off"
    assert hass.states.get(_eid(hass, "sensor", "alert_level")).state == "fault"
    assert hass.states.get(_eid(hass, "sensor", "active_alerts")).state == "Battery fault · Connected to the grid"
    details = hass.states.get(_eid(hass, "sensor", "alerts")).attributes["details"]
    assert details[0]["description"] == "Battery fault"

    # Still there after 10 minutes: problem + repair issue
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(problem).state == "on"
    issue_id = f"alert_{entry.entry_id}_BatteryFault"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.severity == ir.IssueSeverity.ERROR
    # 2.8.1 (#29): no repair is named after the gateway DIN (it holds the
    # serial number, and repair names appear unredacted in diagnostics).
    assert not [i for (domain, i) in ir.async_get(hass).issues if domain == DOMAIN and DIN in i]

    # Cleared: problem off, repair gone, "cleared" event
    fake_powerwall.alert_list = ["SystemConnectedToGrid"]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(problem).state == "off"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert hass.states.get(event).attributes["event_type"] == "cleared"


def test_calibration_comms_and_power_limit_alerts() -> None:
    assert describe("BatteryCalibration")[0] == SEVERITY_STATUS
    assert describe("RealPowerConfigLimited")[0] == SEVERITY_STATUS
    assert describe("BatteryComms")[0] == "warning"
    # Calibrating or a configured power limit is normal operation.
    assert level(["SystemConnectedToGrid", "BatteryCalibration", "RealPowerConfigLimited"]) == "ok"
    assert level(["BatteryComms"]) == "warning"
    assert summary(["BatteryCalibration"]) == "Battery calibrating"


def test_calibration_requested_is_a_status() -> None:
    severity, text = describe("CalibrationRequested")
    assert severity == SEVERITY_STATUS
    assert "calibration has started" in text
    # Listed while a calibration runs or waits: it must not raise the level.
    assert level(["SystemConnectedToGrid", "CalibrationRequested"]) == "ok"
    assert summary(["CalibrationRequested"]) == "Calibration requested"


def test_ramp_rate_limited_is_a_status_and_implausible_solar_a_notice() -> None:
    """2.9.0 (#40): RampRateLimited comes and goes while the battery charges,
    so it must not change the alert level; PWS_a007 is a known notice."""
    assert describe("RampRateLimited")[0] == SEVERITY_STATUS
    assert level(["SystemConnectedToGrid", "RampRateLimited"]) == "ok"
    assert summary(["RampRateLimited"]) == "Power ramp limited"
    severity, text = describe("PWS_a007_MciPvIrrationalABC")
    assert severity == SEVERITY_NOTICE and text != "PWS_a007_MciPvIrrationalABC"
    assert level(["SystemConnectedToGrid", "PWS_a007_MciPvIrrationalABC"]) == "notice"
    assert summary(["PWS_a007_MciPvIrrationalABC"]) == "Solar readings implausible"


def test_charge_only_from_solar_override_means_grid_charging_is_allowed() -> None:
    """2.10.0: the alert is listed while grid charging is on (three weeks on a
    Powerwall 3); the text said grid charging was not allowed."""
    severity, text = describe("ChargeOnlyFromSolarOverride")
    assert severity == SEVERITY_STATUS
    assert text.startswith("Charging from the grid is allowed") and "not allowed" not in text
    assert summary(["ChargeOnlyFromSolarOverride"]) == "Grid charging allowed"
    # Still a status: it must not raise the level.
    assert level(["SystemConnectedToGrid", "ChargeOnlyFromSolarOverride"]) == "ok"
    # The other solar-only code keeps its own meaning.
    assert summary(["SolarChargeOnlyLimited"]) == "Charge limited to solar"


def test_powerwall_3_solar_and_arc_fault_codes_are_described() -> None:
    """2.10.0 (#49): 12 codes seen on a Powerwall 3 on firmware 26.42.1 and
    26.42.2. Notices, except the arc-fault detector's fault."""
    notices = ["PWS_a008_MciPvIrrationalDEF", "PWS_a039_PvUnavailable", "PCH_a032_invLostCurrentControl",
               "PWS_a088_AfciSvmBaselineArc", "PWS_a083_AfciSvmTriggered", "PWS_a067_AfciEarlyWarning",
               "PWS_a068_AfciLateWarning", "PWS_a011_AfciFaultData1", "PWS_a022_AfciFaultData2",
               "PWS_a023_AfciFaultData3", "PWS_a026_AfciFaultData6"]
    for code in notices:
        severity, text = describe(code)
        assert severity == SEVERITY_NOTICE and text != code, code
        assert summary([code]) not in (code, text), code  # a short label of its own
    assert level(["SystemConnectedToGrid", *notices]) == "notice"
    # Inputs D–F read like A–C, and the two can be told apart when both are listed.
    assert describe("PWS_a008_MciPvIrrationalDEF")[1].startswith(
        describe("PWS_a007_MciPvIrrationalABC")[1].split(" (A–C)")[0])
    assert summary(["PWS_a007_MciPvIrrationalABC", "PWS_a008_MciPvIrrationalDEF"]) == \
        "Solar readings implausible · Solar readings implausible (D–F)"
    # The detector's data codes share one description and keep their numbers.
    assert len({describe(code)[1] for code in notices[-4:]}) == 1
    assert summary(notices[-4:]) == "Arc-fault data 1 · Arc-fault data 2 · Arc-fault data 3 · Arc-fault data 6"
    # A fault by its name: a warning, a problem once it has lasted.
    assert describe("PWS_a010_AfciFault") == (SEVERITY_WARNING, "The Powerwall's arc-fault detector reported a fault")
    assert level(["SystemConnectedToGrid", *notices, "PWS_a010_AfciFault"]) == "warning"
    assert problem_after("PWS_a010_AfciFault", PROBLEM_AFTER) == PROBLEM_AFTER


def test_grid_codes_commissioning_and_solar_meter_alerts() -> None:
    assert describe("GridCodesWrite")[0] == SEVERITY_STATUS
    assert describe("PodCommissionTime")[0] == SEVERITY_STATUS
    assert describe("SolarMeterComms")[0] == "warning"
    assert level(["SystemConnectedToGrid", "GridCodesWrite", "PodCommissionTime"]) == "ok"
    assert level(["SolarMeterComms"]) == "warning"
    assert summary(["SolarMeterComms"]) == "Solar meter comms lost"


def test_battery_software_optimiser_and_ev_charger_alerts() -> None:
    assert describe("BMS_a023_SW_Assertion") == (
        SEVERITY_NOTICE, "Battery management software reported an internal error")
    assert describe("OpticasterRetry")[0] == SEVERITY_NOTICE
    assert describe("EVSEMIA")[0] == SEVERITY_NOTICE
    assert describe("UserEVSEMIA")[0] == SEVERITY_NOTICE
    assert describe("EVSENotChargingWhenAllowed") == (
        SEVERITY_NOTICE, "An EV charger (Wall Connector) is not charging although it is allowed to")
    assert level(["SystemConnectedToGrid", "OpticasterRetry", "EVSEMIA"]) == "notice"
    assert level(["EVSEMIA", "UserEVSEMIA", "EVSENotChargingWhenAllowed"]) == "notice"
    assert summary(["UserEVSEMIA", "EVSENotChargingWhenAllowed"]) == (
        "EV charger not charging · EV charger not responding (user alert)")
    assert level(["EVSEMIA", "BMS_a023_SW_Assertion"]) == "notice"
    assert summary(["EVSEMIA", "OpticasterRetry", "BMS_a023_SW_Assertion"]) == (
        "Battery software error · EV charger not responding · Optimiser retrying")
    # 2.8.1 (#29): a battery software error that lasts for days (seen on a
    # healthy Powerwall 3 after a firmware update) is not a Problem, nor are the
    # other notices.
    t = AlertTracker()
    now = dt_util.utcnow()
    t.update([], {}, now)
    t.update(["BMS_a023_SW_Assertion", "OpticasterRetry", "EVSEMIA", "UserEVSEMIA",
              "EVSENotChargingWhenAllowed"], {}, now)
    assert t.problems(now + timedelta(minutes=9)) == []
    assert t.problems(now + timedelta(days=7)) == []


async def test_battery_calibrating_sensor(hass: HomeAssistant, fake_powerwall, freezer) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, title="Powerwall")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    calibrating = _eid(hass, "binary_sensor", "battery_calibrating")
    state = hass.states.get(calibrating)
    assert state.state == "off" and state.attributes["device_class"] == "running"

    async def reading(*alerts: str) -> None:
        freezer.tick(timedelta(seconds=30))
        fake_powerwall.alert_list = ["SystemConnectedToGrid", *alerts]
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()

    # A Powerwall 3 lists only CalibrationRequested while it calibrates.
    await reading("CalibrationRequested")
    assert hass.states.get(calibrating).state == "on"
    assert hass.states.get(_eid(hass, "sensor", "alert_level")).state == "ok"
    # Still listed after the calibration ended, with an end alert: off.
    await reading("CalibrationRequested", "BMS_a045_SW_SOC_Change")
    assert hass.states.get(calibrating).state == "off"
    attrs = hass.states.get(calibrating).attributes
    assert attrs["last_end"] == "recalibrated" and attrs["last_ended"] and attrs["started"] is None
    # The end alert clears before the request: still off, still the same end.
    await reading("CalibrationRequested")
    assert hass.states.get(calibrating).state == "off"
    assert hass.states.get(calibrating).attributes == attrs
    await reading()
    await reading()
    assert hass.states.get(calibrating).attributes == attrs
    saved = entry.runtime_data.coordinator._state_to_save()["calibration"]
    assert saved["last_end"] == "recalibrated"
    # Other firmware reports BatteryCalibration: on until two readings miss it.
    await reading("BatteryCalibration")
    assert hass.states.get(calibrating).state == "on"
    await reading()
    assert hass.states.get(calibrating).state == "on"
    await reading()
    assert hass.states.get(calibrating).state == "off"
    assert hass.states.get(calibrating).attributes["last_end"] == "cleared"


def test_calibration_alert_kept_through_one_reading_without_it() -> None:
    """11-27: one reading mid-calibration listed neither CalibrationRequested
    nor FWUpdateSucceeded. A calibration alert is cleared only when the next
    reading misses it too; other alerts clear at once."""
    t = AlertTracker()
    now = _t("2026-11-27T07:00:00+00:00")
    t.update(["SystemConnectedToGrid", "FWUpdateSucceeded"], {}, now)
    t.update(["SystemConnectedToGrid", "FWUpdateSucceeded", "CalibrationRequested"], {}, now + timedelta(minutes=1))
    changes = t.update(["SystemConnectedToGrid"], {}, now + timedelta(minutes=2))
    assert [(c.kind, c.name) for c in changes] == [("cleared", "FWUpdateSucceeded")]
    assert t.since["CalibrationRequested"] == now + timedelta(minutes=1)
    assert calibrating(t.details())
    # Back in the next reading: no change, same start time.
    assert t.update(["SystemConnectedToGrid", "CalibrationRequested"], {}, now + timedelta(minutes=3)) == []
    assert t.since["CalibrationRequested"] == now + timedelta(minutes=1)
    # Missing from two readings in a row: cleared at the second. A refresh
    # seconds after the first can be the same reading from pypowerwall's
    # cache, and doesn't count.
    assert t.update(["SystemConnectedToGrid"], {}, now + timedelta(minutes=4)) == []
    assert t.update(["SystemConnectedToGrid"], {}, now + timedelta(minutes=4, seconds=2)) == []
    changes = t.update(["SystemConnectedToGrid"], {}, now + timedelta(minutes=5))
    assert [(c.kind, c.name) for c in changes] == [("cleared", "CalibrationRequested")]
    assert not calibrating(t.details())
    # An end alert in the reading that misses the request still ends it at once.
    t.update(["CalibrationRequested"], {}, now + timedelta(minutes=6))
    t.update([], {"Powerwall 3": ["BMS_a045_SW_SOC_Change"]}, now + timedelta(minutes=7))
    assert "CalibrationRequested" in t.since and not calibrating(t.details())


def _row(alert: str, since: str) -> dict:
    return {"alert": alert, "since": since}


def test_calibrating_ends_at_an_end_alert_raised_after_the_request() -> None:
    req = _row("CalibrationRequested", "2026-11-29T02:57:47+00:00")
    assert calibrating([req])
    assert calibrating([_row("BatteryCalibration", "2026-11-29T03:00:00+00:00")])
    assert not calibrating([])
    # Ended: an end alert raised with or after the request.
    assert not calibrating([req, _row("BMS_a045_SW_SOC_Change", "2026-11-29T08:44:43+00:00")])
    assert not calibrating([req, _row("BMS_a023_SW_Assertion", "2026-11-29T02:57:47+00:00")])
    # An end alert left over from before the request doesn't end the new one.
    assert calibrating([_row("BMS_a023_SW_Assertion", "2026-11-27T14:05:00+00:00"), req])
    # A time that can't be read: assume the calibration ended.
    assert not calibrating([req, _row("BMS_a023_SW_Assertion", "")])


def _t(text: str):
    return datetime.fromisoformat(text)


def test_calibration_tracker_says_how_it_ended() -> None:
    t = CalibrationTracker()
    req = _row("CalibrationRequested", "2026-11-27T07:12:44+00:00")
    old_error = _row("BMS_a023_SW_Assertion", "2026-11-20T00:00:00+00:00")
    t.update([old_error], _t("2026-11-27T07:00:00+00:00"))
    assert t.attributes() == {"started": None, "last_ended": None, "last_end": None}
    t.update([old_error, req], _t("2026-11-27T07:12:44+00:00"))
    assert t.attributes()["started"] == "2026-11-27T07:12:44+00:00"
    # Ours: the request cleared in the reading the batteries raised BMS_a023.
    t.update([_row("BMS_a023_SW_Assertion", "2026-11-27T14:05:00+00:00")], _t("2026-11-27T14:05:00+00:00"))
    assert t.attributes() == {"started": None, "last_ended": "2026-11-27T14:05:00+00:00",
                              "last_end": "software_error"}
    # An end alert left over from before the calibration: just "cleared".
    t.update([old_error, req], _t("2026-11-28T01:00:00+00:00"))
    t.update([old_error], _t("2026-11-28T02:00:00+00:00"))
    assert t.last_end == "cleared"
    # Saved and restored; rubbish is dropped.
    again = CalibrationTracker()
    again.restore(t.as_dict())
    assert again.attributes() == t.attributes()
    again.restore({"started": "not a time", "last_ended": "2026-11-28T02:00:00", "last_end": "exploded"})
    assert again.attributes() == {"started": None, "last_ended": None, "last_end": None}
    # A request whose time can't be read starts now.
    t.update([{"alert": "CalibrationRequested", "since": None}], _t("2026-11-29T00:00:00+00:00"))
    assert t.attributes()["started"] == "2026-11-29T00:00:00+00:00"


def test_calibration_does_not_start_again_when_its_end_alert_clears() -> None:
    """The request can stay listed after the calibration ended. When the end
    alert (BMS_a045, short-lived) clears first, that request doesn't start
    another calibration; BatteryCalibration or a new request does."""
    t = CalibrationTracker()
    req = _row("CalibrationRequested", "2026-12-01T02:00:00+00:00")
    t.update([req], _t("2026-12-01T02:00:00+00:00"))
    t.update([req, _row("BMS_a045_SW_SOC_Change", "2026-12-01T08:00:00+00:00")], _t("2026-12-01T08:00:00+00:00"))
    ended = {"started": None, "last_ended": "2026-12-01T08:00:00+00:00", "last_end": "recalibrated"}
    assert t.attributes() == ended
    t.update([req], _t("2026-12-01T08:05:00+00:00"))
    assert not t.calibrating([req]) and t.attributes() == ended
    # Kept across a restart.
    again = CalibrationTracker()
    again.restore(t.as_dict())
    assert not again.calibrating([req])
    assert again.calibrating([req, _row("BatteryCalibration", "2026-12-02T00:00:00+00:00")])
    again.update([_row("CalibrationRequested", "2026-12-05T02:00:00+00:00")], _t("2026-12-05T02:00:00+00:00"))
    assert again.attributes()["started"] == "2026-12-05T02:00:00+00:00"


async def test_calibration_hold_lasts_until_the_next_full_read(hass: HomeAssistant, fake_powerwall, freezer) -> None:
    """With fast polling, a fast poll carries the last full read's alerts: a
    calibration alert missing from one full read is kept until the next full
    read, not cleared at the next fast poll. Nor by a refresh asked for
    seconds later (a setting change, a dispatch call): pypowerwall may answer
    that from its cache."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, options={"power_interval": 5}, title="Powerwall")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    calibrating_id = _eid(hass, "binary_sensor", "battery_calibrating")

    async def poll(full: bool) -> None:
        if full:
            freezer.tick(timedelta(seconds=30))
            coordinator._full_at -= 60  # noqa: SLF001 (the polling interval has passed)
        await coordinator._async_refresh(log_failures=True, scheduled=True)  # noqa: SLF001
        await hass.async_block_till_done()
        assert coordinator.data["full_read"] is full

    fake_powerwall.alert_list = ["SystemConnectedToGrid", "CalibrationRequested"]
    await poll(True)
    since = coordinator.alerts.since["CalibrationRequested"]
    fake_powerwall.alert_list = ["SystemConnectedToGrid"]
    await poll(True)
    await poll(False)
    freezer.tick(timedelta(seconds=2))
    await coordinator.async_refresh()  # asked for: a full read
    await hass.async_block_till_done()
    assert coordinator.data["full_read"] is True
    await poll(False)
    assert coordinator.alerts.since.get("CalibrationRequested") == since
    assert hass.states.get(calibrating_id).state == "on"
    fake_powerwall.alert_list = ["SystemConnectedToGrid", "CalibrationRequested"]
    await poll(True)
    assert coordinator.alerts.since["CalibrationRequested"] == since
    assert coordinator.calibration.last_end is None
    # Missing from two full reads: cleared.
    fake_powerwall.alert_list = ["SystemConnectedToGrid"]
    await poll(True)
    await poll(False)
    await poll(True)
    assert "CalibrationRequested" not in coordinator.alerts.since
    assert hass.states.get(calibrating_id).state == "off"
    assert coordinator.calibration.last_end == "cleared"
