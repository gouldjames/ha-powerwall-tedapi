"""Failure paths: gateway reads that fail one by one, restores that fail,
backup events that can't be read, and signed-only commands on a Wi-Fi entry."""
from __future__ import annotations

import logging
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi.const import DOMAIN

from .conftest import DIN, FakePowerwall, local

V1R = {"connection_mode": "v1r", "host": "192.168.1.50", "wifi_host": "",
       "rsa_key_path": "/tmp/key.pem", "gw_pwd": "ABCDE12345", "scan_interval": 30}
WIFI = {"connection_mode": "wifi", "host": "192.168.91.1", "gw_pwd": "pw", "scan_interval": 30}


async def _setup(hass: HomeAssistant, data: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=data, title="Powerwall")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _eid(hass: HomeAssistant, platform: str, key: str) -> str:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{DIN}_{key}")


def _raise(*args, **kwargs):
    raise ConnectionError("gateway hiccup")


async def test_optional_reads_fail_one_by_one(hass: HomeAssistant, fake_powerwall) -> None:
    """Vitals, version, meters, status, alerts and backup time can each fail
    without taking the readings that did work with them."""
    failing = ("vitals", "version", "poll", "system_status", "status", "alerts", "get_time_remaining")
    with patch.multiple(FakePowerwall, **{name: _raise for name in failing}):
        entry = await _setup(hass, V1R)
        data = entry.runtime_data.coordinator.data
    assert entry.state is ConfigEntryState.LOADED
    assert data["din"] == DIN
    assert data["firmware_version"] is None
    assert all(value is None for value in data["energy"].values())
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "50.0"


ZERO_POWER = {"site": 0.0, "solar": 0.0, "battery": 0.0, "load": 0.0}
POWER_KEYS = ("solar_power", "battery_power", "grid_power", "home_power")


async def test_unread_meters_are_not_zero_watts(hass: HomeAssistant, fake_powerwall) -> None:
    """pypowerwall's power() gives 0.0 for every reading when the meters
    can't be read: unknown here, not a recorded 0 W."""
    with patch.multiple(FakePowerwall, poll=_raise, power=lambda self: dict(ZERO_POWER)):
        entry = await _setup(hass, V1R)
        data = entry.runtime_data.coordinator.data
    assert all(data[key] is None for key in POWER_KEYS)
    for key in (*POWER_KEYS, "grid_import_power", "battery_charge_power"):
        assert hass.states.get(_eid(hass, "sensor", key)).state == "unknown"
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "50.0"


async def test_partly_read_meters_keep_what_was_read(hass: HomeAssistant, fake_powerwall) -> None:
    """A meters payload with only the site section: pypowerwall's power()
    leaves solar, battery and home at 0.0. Only the grid reading is real, and
    the readings come from the meters payload, not from power()."""
    partial = {"site": {"instant_power": 100.0, "energy_imported": 1_000_000, "energy_exported": 2_000_000}}
    with patch.multiple(FakePowerwall, poll=lambda self, path: partial,
                        power=lambda self: dict(ZERO_POWER)):
        entry = await _setup(hass, V1R)
        data = entry.runtime_data.coordinator.data
    assert data["grid_power"] == 100.0
    assert data["solar_power"] is None and data["battery_power"] is None and data["home_power"] is None
    assert data["energy"]["grid_energy_imported"] == 1000.0


async def test_a_real_zero_is_kept(hass: HomeAssistant, fake_powerwall) -> None:
    night = {"site": {"instant_power": 400.0}, "battery": {"instant_power": 0.0},
             "solar": {"instant_power": 0}, "load": {"instant_power": 400.0}}
    with patch.multiple(FakePowerwall, poll=lambda self, path: night,
                        power=lambda self: dict(ZERO_POWER)):
        entry = await _setup(hass, V1R)
        data = entry.runtime_data.coordinator.data
    assert data["solar_power"] == 0.0 and data["battery_power"] == 0.0
    assert data["grid_power"] == 400.0 and data["home_power"] == 400.0
    assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "0.0"


async def test_home_power_never_below_zero(hass: HomeAssistant, fake_powerwall) -> None:
    """2.9.0: the gateway's load reading dips below 0 W now and then."""
    dip = {"site": {"instant_power": -2500.0}, "battery": {"instant_power": 0.0},
           "solar": {"instant_power": 1700.0}, "load": {"instant_power": -804.0}}
    with patch.multiple(FakePowerwall, poll=lambda self, path: dip, power=lambda self: dict(ZERO_POWER)):
        entry = await _setup(hass, V1R)
        coordinator = entry.runtime_data.coordinator
        assert coordinator.data["home_power"] == 0.0
        assert hass.states.get(_eid(hass, "sensor", "home_power")).state == "0.0"
        # Fast polls too.
        assert coordinator._fetch_live(local(fake_powerwall))["home_power"] == 0.0


def test_cloud_home_power_never_below_zero() -> None:
    from custom_components.tesla_tedapi.cloud import live_readings  # noqa: PLC0415

    assert live_readings({"load_power": -120.5, "solar_power": 10})["home_power"] == 0.0
    assert live_readings({"load_power": 300})["home_power"] == 300.0
    assert "home_power" not in live_readings({"solar_power": 10})


async def test_din_read_failing_retries_setup(hass: HomeAssistant, fake_powerwall) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R, title="Powerwall")
    entry.add_to_hass(hass)
    with patch.object(FakePowerwall, "din", _raise):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("setter", [_raise, lambda self, mode: None, lambda self, mode: {"error": "refused"}])
async def test_restore_that_fails_is_logged(hass: HomeAssistant, fake_powerwall, caplog, setter) -> None:
    """The gateway drops the export rule and writing it back fails (an error,
    or the gateway refuses): logged, not counted as restored, still shown."""
    entry = await _setup(hass, V1R)
    fake_powerwall.export_rule = None
    with patch.object(FakePowerwall, "set_grid_export", setter), caplog.at_level(logging.WARNING):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
    assert any(r.levelno == logging.WARNING and "restoring pv_only failed" in r.getMessage()
               for r in caplog.records)
    state = hass.states.get(_eid(hass, "select", "grid_export"))
    assert state.state == "pv_only"
    assert state.attributes["restored_count"] == 0
    assert state.attributes["missing_on_powerwall"] is True


@pytest.mark.parametrize("read", [_raise, lambda self: None])
async def test_backup_events_unreadable_from_the_start(hass: HomeAssistant, fake_powerwall, read) -> None:
    with patch.object(FakePowerwall, "get_backup_events", read):
        entry = await _setup(hass, V1R)
    assert entry.runtime_data.coordinator.data["backup_event"] is None


async def test_signed_only_commands_refused_on_wifi(hass: HomeAssistant, fake_powerwall) -> None:
    """The services check this first; the coordinator refuses too."""
    entry = await _setup(hass, WIFI)
    coordinator = entry.runtime_data.coordinator
    for call, args in ((coordinator._max_backup, (60,)), (coordinator._send_island, (True,)),
                       (coordinator._send_dispatch, (1000.0, 60)), (coordinator._send_resume, ())):
        with pytest.raises(HomeAssistantError):
            call(*args)
    assert not local(fake_powerwall).dispatches


async def test_max_backup_refused_by_gateway(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    with patch.object(FakePowerwall, "schedule_max_backup", lambda self, duration_seconds=0: False), \
            pytest.raises(HomeAssistantError):
        await entry.runtime_data.coordinator.async_max_backup(30)


async def test_grid_status_read_fails_quietly(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    with patch.object(FakePowerwall, "grid_status", _raise):
        assert await coordinator.async_read_grid_status() is None
    coordinator._pw = None  # no client (gateway down)
    assert await coordinator.async_read_grid_status() is None


async def test_no_password_counts_as_password_problem(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    coordinator._gw_pwd = ""
    assert coordinator._classify_failure() == "password"


async def test_successful_restore_is_info_not_warning(hass: HomeAssistant, fake_powerwall, caplog) -> None:
    """The hourly drop is normal: a successful restore logs at INFO only."""
    entry = await _setup(hass, V1R)
    fake_powerwall.export_rule = None
    with caplog.at_level(logging.DEBUG, logger="custom_components.tesla_tedapi"):
        await entry.runtime_data.coordinator.async_refresh()
        await hass.async_block_till_done()
    restored = [r for r in caplog.records if "restored it to pv_only" in r.getMessage()]
    assert restored and all(r.levelno == logging.INFO for r in restored)
    assert not [r for r in caplog.records
                if r.levelno >= logging.WARNING and r.name.startswith("custom_components.tesla_tedapi")]
    assert hass.states.get(_eid(hass, "select", "grid_export")).attributes["restored_count"] == 1


class _DropsDuringACommand:
    """The gateway client as a command sees it while a poll fails: once the
    command has checked the connection, the coordinator's own reference is gone."""

    def __init__(self, coordinator, pw) -> None:
        self._coordinator, self._pw = coordinator, pw

    @property
    def tedapi_mode(self) -> str:
        self._coordinator._pw = None
        return self._pw.tedapi_mode

    def __getattr__(self, name: str):
        return getattr(self._pw, name)


@pytest.mark.parametrize(("method", "args", "sent"), [
    ("_max_backup", (60,), lambda pw: pw.writes[-1] == ("max_backup", 3600)),
    ("_max_backup", (None,), lambda pw: pw.writes[-1] == ("max_backup", None)),
    ("_send_island", (True,), lambda pw: pw.writes[-1] == ("island", 6)),
    ("_send_island", (False,), lambda pw: pw.writes[-1] == ("island", 1)),
    ("_send_dispatch", (-3000, 120), lambda pw: pw.dispatches[-1] == (-3000, 120)),
    ("_send_resume", (), lambda pw: pw.resumes == 1),
    ("_set_solar_curtailment", (True,), lambda pw: pw.writes[-1][0] == "config"),
], ids=["start max backup", "cancel max backup", "go off-grid", "reconnect", "dispatch", "resume", "curtailment"])
async def test_command_survives_a_poll_that_drops_the_connection(
        hass: HomeAssistant, fake_powerwall, method: str, args: tuple, sent) -> None:
    """2.7.0: a poll that fails while a command is on its way clears the
    coordinator's gateway client; the command keeps the one it started with."""
    entry = await _setup(hass, V1R)
    coordinator = entry.runtime_data.coordinator
    pw = local(fake_powerwall)
    coordinator._pw = _DropsDuringACommand(coordinator, coordinator._pw)
    await hass.async_add_executor_job(getattr(coordinator, method), *args)
    assert coordinator._pw is None
    assert sent(pw)
