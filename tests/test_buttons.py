"""2.6.0: buttons that end a battery dispatch, a max backup or an off-grid run
(signed connection only)."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.tesla_tedapi import button
from custom_components.tesla_tedapi.const import DOMAIN, EVENT_DISPATCH_ENDED, EVENT_OFF_GRID_ENDED

from .conftest import DIN, FakeTedapi, local
from .test_storm import ACCOUNT, V1R, WIFI, _eid, _refresh, _setup

KEYS = ("stop_dispatch", "cancel_max_backup", "reconnect_grid")
# Added in 2.10.0; signed connection only, like the others.
NEW_KEYS = ("start_max_backup", "delay_calibration", "freeze_charge_only", "freeze_discharge_only")


async def _press(hass: HomeAssistant, key: str) -> None:
    await hass.services.async_call(BUTTON_DOMAIN, SERVICE_PRESS,
                                   {ATTR_ENTITY_ID: _eid(hass, "button", key)}, blocking=True)
    await hass.async_block_till_done()


async def test_buttons_on_a_signed_connection(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    names = {key: hass.states.get(_eid(hass, "button", key)).name for key in KEYS}
    assert names == {"stop_dispatch": "Powerwall TEDAPI Stop battery dispatch",
                     "cancel_max_backup": "Powerwall TEDAPI Cancel max backup",
                     "reconnect_grid": "Powerwall TEDAPI Reconnect to the grid"}


async def test_entity_ids_match_the_docs(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    assert {_eid(hass, "button", key) for key in KEYS} == {
        "button.powerwall_tedapi_stop_battery_dispatch",
        "button.powerwall_tedapi_cancel_max_backup",
        "button.powerwall_tedapi_reconnect_to_the_grid",
    }


async def test_no_buttons_over_wifi(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, {**WIFI, **ACCOUNT})
    assert all(_eid(hass, "button", key) is None for key in (*KEYS, *NEW_KEYS, "go_off_grid"))


async def test_stop_dispatch(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    ended = async_capture_events(hass, EVENT_DISPATCH_ENDED)
    await hass.services.async_call(DOMAIN, "dispatch_battery_power",
                                   {"power_watts": 2000, "duration_seconds": 1800}, blocking=True)
    assert entry.runtime_data.dispatch.active
    await _press(hass, "stop_dispatch")
    assert not entry.runtime_data.dispatch.active
    assert local(fake_powerwall).resumes == 1
    assert [e.data["reason"] for e in ended] == ["stopped"]
    assert hass.states.get(_eid(hass, "binary_sensor", "dispatch_active")).state == "off"


async def test_stop_dispatch_without_a_session(hass: HomeAssistant, fake_powerwall) -> None:
    """Like resume_battery_operation: hands the battery back anyway (a
    dispatch left over from before a restart), without an ended event."""
    await _setup(hass, V1R)
    ended = async_capture_events(hass, EVENT_DISPATCH_ENDED)
    await _press(hass, "stop_dispatch")
    assert local(fake_powerwall).resumes == 1
    assert ended == []


async def test_cancel_max_backup(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    await hass.services.async_call(DOMAIN, "start_max_backup", {"duration_minutes": 60}, blocking=True)
    await hass.async_block_till_done()
    event = _eid(hass, "binary_sensor", "backup_event")
    assert hass.states.get(event).state == "on"
    await _press(hass, "cancel_max_backup")
    assert local(fake_powerwall).writes[-1] == ("max_backup", None)
    assert hass.states.get(event).state == "off"


async def test_freeze_buttons(hass: HomeAssistant, fake_powerwall) -> None:
    """2.10.0: freeze_battery in one direction, for the longest a dispatch
    runs (24 hours) or until Stop battery dispatch."""
    entry = await _setup(hass, V1R)
    assert {key: _eid(hass, "button", key) for key in ("freeze_charge_only", "freeze_discharge_only")} == {
        "freeze_charge_only": "button.powerwall_tedapi_freeze_battery_charge_only",
        "freeze_discharge_only": "button.powerwall_tedapi_freeze_battery_discharge_only"}
    session = entry.runtime_data.dispatch
    active = _eid(hass, "binary_sensor", "dispatch_active")

    await _press(hass, "freeze_discharge_only")
    state = session.as_dict()
    assert state["active"] and state["freeze"] == "discharge_only"
    assert (session.state.ends - session.state.started).total_seconds() == 24 * 3600
    # The action's defaults: a discharge stops at the backup reserve, and the
    # power may go up to Largest dispatch power.
    assert state["min_soc"] == entry.runtime_data.coordinator.data["reserve"]
    assert state["max_power_watts"] == 10000
    assert hass.states.get(active).attributes["freeze"] == "discharge_only"

    # The other direction replaces it, as a new action call would.
    await _press(hass, "freeze_charge_only")
    assert session.as_dict()["freeze"] == "charge_only"
    assert local(fake_powerwall).dispatches[-1][0] <= 0  # never a discharge

    ended = async_capture_events(hass, EVENT_DISPATCH_ENDED)
    await _press(hass, "stop_dispatch")
    assert not session.active
    assert [e.data["reason"] for e in ended] == ["stopped"]
    assert hass.states.get(active).state == "off"


async def test_start_max_backup_button(hass: HomeAssistant, fake_powerwall) -> None:
    """2.10.0: starts a max backup of 24 hours; Cancel max backup ends it."""
    await _setup(hass, V1R)
    entity_id = _eid(hass, "button", "start_max_backup")
    assert entity_id == "button.powerwall_tedapi_start_max_backup"
    assert hass.states.get(entity_id).name == "Powerwall TEDAPI Start max backup"
    await _press(hass, "start_max_backup")
    assert local(fake_powerwall).writes[-1] == ("max_backup", 24 * 3600)
    event = _eid(hass, "binary_sensor", "backup_event")
    assert hass.states.get(event).state == "on"
    await _press(hass, "cancel_max_backup")
    assert local(fake_powerwall).writes[-1] == ("max_backup", None)
    assert hass.states.get(event).state == "off"


async def test_start_max_backup_button_refused(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    with (patch.object(fake_powerwall, "schedule_max_backup", lambda self, duration_seconds=7200: False),
          pytest.raises(HomeAssistantError) as err):
        await _press(hass, "start_max_backup")
    assert err.value.translation_key == "backup_event_refused"


async def test_reconnect_grid(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    ended = async_capture_events(hass, EVENT_OFF_GRID_ENDED)
    await hass.services.async_call(DOMAIN, "go_off_grid", {"confirm": True, "duration_minutes": 30},
                                   blocking=True)
    await hass.async_block_till_done()
    await _press(hass, "reconnect_grid")
    assert local(fake_powerwall).writes[-1] == ("island", 1)
    assert [e.data["reason"] for e in ended] == ["requested"]
    grid = hass.states.get(_eid(hass, "binary_sensor", "grid_connected"))
    assert grid.attributes["off_grid_run"] is False


async def _enable_go_off_grid(hass: HomeAssistant, entry) -> None:
    registry = er.async_get(hass)
    registry.async_update_entity(registry.async_get_entity_id("button", DOMAIN, f"{DIN}_go_off_grid"),
                                 disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_go_off_grid_button(hass: HomeAssistant, fake_powerwall) -> None:
    """2.10.0: disabled by default (one press disconnects the house). It
    reconnects after 60 minutes or at 30 % battery, whichever comes first."""
    entry = await _setup(hass, V1R)  # battery 50 %, backup reserve 20 %
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("button", DOMAIN, f"{DIN}_go_off_grid")
    assert entity_id == "button.powerwall_tedapi_go_off_grid"
    assert registry.async_get(entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(entity_id) is None

    await _enable_go_off_grid(hass, entry)
    assert hass.states.get(entity_id).name == "Powerwall TEDAPI Go off-grid"
    await _press(hass, "go_off_grid")
    assert [w for w in local(fake_powerwall).writes if w[0] == "island"] == [("island", 6)]
    run = entry.runtime_data.off_grid.state
    assert run.min_soc == 30.0 and (run.ends - run.started).total_seconds() == 60 * 60
    grid = hass.states.get(_eid(hass, "binary_sensor", "grid_connected"))
    assert grid.state == "off" and grid.attributes["reconnect_below"] == 30.0
    # Off-grid now: there is nothing to press until the house is back on the grid.
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    assert hass.states.get(_eid(hass, "button", "reconnect_grid")).state != STATE_UNAVAILABLE


async def test_go_off_grid_button_refused_on_a_low_battery(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _enable_go_off_grid(hass, entry)
    fake_powerwall.soe = 33.0  # 29.5 % on the app scale
    await _refresh(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "go_off_grid")
    assert err.value.translation_key == "off_grid_battery_low"
    assert err.value.translation_placeholders["limit"] == "30.0"
    assert not [w for w in local(fake_powerwall).writes if w[0] == "island"]


async def test_go_off_grid_button_keeps_above_a_higher_backup_reserve(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _enable_go_off_grid(hass, entry)
    local(fake_powerwall).settings["reserve"] = 60.0  # battery 50 %
    await _refresh(hass, entry)
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "go_off_grid")
    assert err.value.translation_placeholders["limit"] == "60.0"
    assert not [w for w in local(fake_powerwall).writes if w[0] == "island"]


async def test_press_errors_reach_the_user(hass: HomeAssistant, fake_powerwall) -> None:
    await _setup(hass, V1R)
    fake_powerwall.contactor_answers = False
    with pytest.raises(HomeAssistantError):
        await _press(hass, "reconnect_grid")


async def test_buttons_unavailable_without_the_gateway(hass: HomeAssistant, fake_powerwall) -> None:
    """The cloud backup keeps the integration running, but these commands are
    local only."""
    entry = await _setup(hass, {**V1R, **ACCOUNT})
    assert hass.states.get(_eid(hass, "button", "stop_dispatch")).state != STATE_UNAVAILABLE
    fake_powerwall.fail_local = True
    entry.runtime_data.coordinator._pw = None
    await _refresh(hass, entry)
    assert entry.runtime_data.coordinator.last_update_success
    for key in KEYS + NEW_KEYS:
        assert hass.states.get(_eid(hass, "button", key)).state == STATE_UNAVAILABLE
    fake_powerwall.fail_local = False
    await _refresh(hass, entry)
    assert hass.states.get(_eid(hass, "button", "stop_dispatch")).state != STATE_UNAVAILABLE


async def _calibration(hass: HomeAssistant, entry, started: str | None, left: int | None = 3) -> None:
    """What a poll publishes: Battery calibrating (started) and the delays left
    (None: the firmware doesn't say)."""
    coordinator = entry.runtime_data.coordinator
    delay = None if left is None else {"calibration_delays_left": left, "calibration_delay_remaining_seconds": 0,
                                       "max_calibration_delays": 5}
    coordinator.async_set_updated_data({
        **coordinator.data, "calibration": {"started": started, "last_ended": None, "last_end": None},
        "calibration_delay": delay})
    await hass.async_block_till_done()


async def test_delay_calibration_button(hass: HomeAssistant, fake_powerwall) -> None:
    """2.10.0: postpones a calibration by 24 hours. A delay can't be taken
    back, so it can only be pressed while a calibration runs or waits."""
    entry = await _setup(hass, V1R)
    entity_id = _eid(hass, "button", "delay_calibration")
    assert entity_id == "button.powerwall_tedapi_delay_battery_calibration"
    assert hass.states.get(entity_id).name == "Powerwall TEDAPI Delay battery calibration"
    # No calibration: not offered, and a press sends nothing.
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    await _press(hass, "delay_calibration")
    assert not [call for client in FakeTedapi.instances for call in client.calls if call[0] == "delay"]

    await _calibration(hass, entry, "2026-12-09T10:00:00+00:00")
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    await _press(hass, "delay_calibration")
    assert [call for client in FakeTedapi.instances for call in client.calls if call[0] == "delay"] == [("delay", 24)]
    assert hass.states.get(_eid(hass, "sensor", "calibration_delays_left")).state == "2"

    # No delay left: not offered. A firmware that doesn't say how many: offered.
    await _calibration(hass, entry, "2026-12-09T10:00:00+00:00", left=0)
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    await _calibration(hass, entry, "2026-12-09T10:00:00+00:00", left=None)
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    # The calibration ended.
    await _calibration(hass, entry, None)
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE


async def test_delay_calibration_button_says_when_the_firmware_refuses(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    await _calibration(hass, entry, "2026-12-09T10:00:00+00:00", left=None)
    FakeTedapi.calibration_supported = False
    with pytest.raises(HomeAssistantError) as err:
        await _press(hass, "delay_calibration")
    assert err.value.translation_key == "not_supported_by_firmware"


def test_parallel_updates() -> None:
    assert button.PARALLEL_UPDATES == 1
