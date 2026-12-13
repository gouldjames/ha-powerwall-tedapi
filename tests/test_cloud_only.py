"""2.10.0: cloud only. An entry without a local connection, for a Powerwall
Home Assistant can't reach on the network: the readings Tesla's cloud has,
and the settings, through a Tesla sign-in. Reconfigure adds a local
connection later, or stops using one; the entry and its entities stay."""
from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi import tesla_cloud
from custom_components.tesla_tedapi.const import DOMAIN
from custom_components.tesla_tedapi.diagnostics import async_get_config_entry_diagnostics

from .conftest import CERT, DIN, TESLEMETRY, FakePowerwall, cloud
from .test_fleet import _setup as _setup_fleet
from .test_storm import ACCOUNT, V1R, WIFI, _eid, _refresh, _setup

CLOUD = {"connection_mode": "cloud", "scan_interval": 30, **ACCOUNT}
FLOW_CLOUD = "custom_components.tesla_tedapi.config_flow.tesla_cloud"
SETUP = "custom_components.tesla_tedapi.async_setup_entry"
LIVE = {"response": {
    "solar_power": 1234.44, "battery_power": -500, "grid_power": 20.0, "load_power": 754.4,
    "percentage_charged": 61.23, "energy_left": 8300.0, "total_pack_energy": 13800.0,
    "grid_status": "Active", "island_status": "on_grid"}}


def _live(self, force=False):
    return {"response": {**LIVE["response"], "timestamp": datetime.now(UTC).isoformat()}}


def _locals() -> list[FakePowerwall]:
    return [p for p in FakePowerwall.instances if p.mode == "local"]


def _keys(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    """The unique id keys of the entry's entities."""
    return {e.unique_id.removeprefix(f"{DIN}_")
            for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}


# -- running -------------------------------------------------------------------


async def test_readings_and_settings_come_from_the_cloud(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, CLOUD)
    coordinator = entry.runtime_data.coordinator
    assert coordinator.cloud_only and coordinator.connection_mode == "cloud"
    assert _locals() == []  # the gateway is never asked
    assert coordinator.connection_path == "cloud"

    solar = hass.states.get(_eid(hass, "sensor", "solar_power"))
    assert solar.state == "1234.4" and solar.attributes["source"] == "cloud"
    assert hass.states.get(_eid(hass, "sensor", "home_power")).state == "754.4"
    assert hass.states.get(_eid(hass, "sensor", "battery_charge_power")).state == "500.0"
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "61.2"
    assert hass.states.get(_eid(hass, "sensor", "battery_full_capacity")).state == "13.8"
    assert hass.states.get(_eid(hass, "sensor", "grid_status")).state == "up"
    assert hass.states.get(_eid(hass, "binary_sensor", "grid_connected")).state == "on"
    # The settings, and the cloud's own entities.
    assert hass.states.get(_eid(hass, "number", "backup_reserve")).state == "20.0"
    assert hass.states.get(_eid(hass, "select", "operation_mode")).state == "self_consumption"
    assert hass.states.get(_eid(hass, "switch", "grid_charging")).state == "off"
    assert hass.states.get(_eid(hass, "switch", "storm_watch")).state == "off"

    health = hass.states.get(_eid(hass, "sensor", "setup_health"))
    assert health.state == "ok" and health.attributes["checks"] == {"cloud_backup": True}

    # Nothing that needs the gateway: no alerts, energy counters, packs,
    # buttons, dispatch or connection sensors.
    keys = _keys(hass, entry)
    assert keys == {
        "solar_power", "battery_power", "grid_power", "home_power", "grid_import_power", "grid_export_power",
        "battery_discharge_power", "battery_charge_power", "battery_level", "battery_full_capacity",
        "battery_energy_remaining", "grid_status", "setup_health", "grid_connected", "storm_watch_active",
        "backup_reserve", "operation_mode", "grid_export", "grid_charging", "storm_watch"}
    assert entry.runtime_data.dispatch is None and entry.runtime_data.off_grid is None


async def test_capacity_sensors_wait_for_teslas_figures(hass: HomeAssistant, fake_powerwall) -> None:
    """Tesla's live status has no capacity figures for some sites (seen on a
    Powerwall 3, Owner API and Fleet API alike): the two capacity sensors are
    made once it has, not left unavailable for good, and then they stay."""
    capacity = {"battery_full_capacity", "battery_energy_remaining"}
    bare = {k: v for k, v in LIVE["response"].items() if k not in ("energy_left", "total_pack_energy")}

    def _bare(self, force=False):
        return {"response": {**bare, "timestamp": datetime.now(UTC).isoformat()}}

    with patch.object(FakePowerwall, "_site_power", _bare):
        entry = await _setup(hass, CLOUD)
    assert not capacity & _keys(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "61.2"

    # The figures arrive: the sensors are made, without a reload.
    coordinator = entry.runtime_data.coordinator
    for backend in coordinator.backends:
        backend.live = None
    # (The fake's client took its live status function when it was made.)
    with patch.object(cloud(fake_powerwall).client, "get_site_power", lambda: _live(None)):
        await _refresh(hass, entry)
    assert capacity <= _keys(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "battery_full_capacity")).state == "13.8"
    assert hass.states.get(_eid(hass, "sensor", "battery_energy_remaining")).state == "8.3"

    # Set up before: kept over a restart whose first reading has none.
    with patch.object(FakePowerwall, "_site_power", _bare):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert capacity <= _keys(hass, entry)
    assert hass.states.get(_eid(hass, "sensor", "battery_full_capacity")).state == "unavailable"


async def test_settings_are_changed_through_the_cloud(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, CLOUD)
        await hass.services.async_call("number", "set_value", {
            "entity_id": _eid(hass, "number", "backup_reserve"), "value": 35}, blocking=True)
        await hass.async_block_till_done()
    assert ("reserve", 35) in cloud(fake_powerwall).writes
    assert _locals() == []
    assert entry.runtime_data.coordinator.data["control_source"] == "cloud"


async def test_local_actions_say_what_they_need(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, CLOUD)
    for action, data, key in (("go_off_grid", {"confirm": True}, "off_grid_needs_v1r"),
                              ("start_max_backup", {"duration_minutes": 60}, "max_backup_needs_v1r"),
                              ("set_site_limit", {"direction": "export", "limit_kw": 5, "confirm": True},
                               "command_needs_v1r")):
        with pytest.raises(ServiceValidationError) as err:
            await hass.services.async_call(DOMAIN, action, data, blocking=True)
        assert err.value.translation_key == key, action
    assert _locals() == [] and cloud(fake_powerwall).writes == []
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["connection_mode"] == "cloud" and diagnostics["connection_path"] == "cloud"
    assert DIN not in str(diagnostics)


async def test_through_a_fleet_api_sign_in(hass: HomeAssistant, fake_powerwall, fleet) -> None:
    stamp = datetime.now(UTC).isoformat()
    fleet.live = {"solar_power": 900.0, "percentage_charged": 40.0, "island_status": "on_grid", "timestamp": stamp}
    entry = await _setup_fleet(hass, {"connection_mode": "cloud", "scan_interval": 30, **TESLEMETRY})
    assert _locals() == []
    assert entry.runtime_data.coordinator.data["control_backend"] == "tesla_fleet"
    assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "900.0"
    assert hass.states.get(_eid(hass, "sensor", "battery_level")).state == "40.0"
    assert hass.states.get(_eid(hass, "sensor", "grid_status")).state == "up"


async def test_the_cloud_not_answering_fails_the_update(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, CLOUD)
        FakePowerwall.cloud_reads_fail = True
        try:
            for backend in entry.runtime_data.coordinator.backends:
                backend.cache = None
            await _refresh(hass, entry)
            coordinator = entry.runtime_data.coordinator
            assert not coordinator.last_update_success and coordinator.connection_path == "none"
            assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "unavailable"
        finally:
            FakePowerwall.cloud_reads_fail = False


async def test_no_cloud_backup_means_not_ready(hass: HomeAssistant, fake_powerwall) -> None:
    """The sign-in went (an entry edited by hand): nothing to read from."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data={"connection_mode": "cloud"}, minor_version=2)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY and _locals() == []


# -- setting up ----------------------------------------------------------------


def _signed_in(sites: list[tesla_cloud.EnergySite]):
    login = tesla_cloud.LoginStart("https://auth.tesla.com/x", "verifier", "state1")
    return (
        patch(f"{FLOW_CLOUD}.start_login", return_value=login),
        patch(f"{FLOW_CLOUD}.exchange_code", return_value={"access_token": "at", "refresh_token": "rt"}),
        patch(f"{FLOW_CLOUD}.token_email", return_value="owner@example.com"),
        patch(f"{FLOW_CLOUD}.energy_sites", return_value=sites),
        patch(f"{FLOW_CLOUD}.save_token"),
        patch(f"{FLOW_CLOUD}.save_site"),
        patch(SETUP, return_value=True),
    )


async def _cloud_only(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["menu_options"] == ["gateway", "scan", "cloud_only"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "cloud_only"})
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "cloud_only"
    assert result["menu_options"] == ["login", "fleet_oauth", "teslemetry"]
    return result


async def _log_in(hass: HomeAssistant, result: dict) -> dict:
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "login"})
    assert result["step_id"] == "login"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"callback": "tesla://auth/callback?code=abc&state=state1"})


async def test_setup_with_a_tesla_account(hass: HomeAssistant) -> None:
    patches = _signed_in([tesla_cloud.EnergySite(42, DIN, "Home")])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = await _log_in(hass, await _cloud_only(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Powerwall {DIN} (cloud)"
    assert result["result"].unique_id == DIN  # the id a local connection gives too
    assert result["data"] == {"connection_mode": "cloud", "scan_interval": 30, "owners_email": "owner@example.com",
                              "owners_authpath": hass.config.path("tesla_tedapi"), "site_id": 42}
    assert result["options"] == {}


async def test_setup_asks_which_site(hass: HomeAssistant) -> None:
    patches = _signed_in([tesla_cloud.EnergySite(7, "OTHER-DIN", "Cabin"), tesla_cloud.EnergySite(42, DIN, "Home")])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = await _log_in(hass, await _cloud_only(hass))
        assert result["type"] is FlowResultType.FORM and result["step_id"] == "site"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"site": "7"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "OTHER-DIN" and result["data"]["site_id"] == 7


async def test_setup_needs_the_gateway_id(hass: HomeAssistant) -> None:
    patches = _signed_in([tesla_cloud.EnergySite(42, "", "Home")])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = await _log_in(hass, await _cloud_only(hass))
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "cloud_no_gateway_id"


async def test_setup_refuses_a_powerwall_already_set_up(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=V1R).add_to_hass(hass)
    patches = _signed_in([tesla_cloud.EnergySite(42, DIN, "Home")])
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
        result = await _log_in(hass, await _cloud_only(hass))
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_setup_with_teslemetry(hass: HomeAssistant, fleet) -> None:
    with patch(SETUP, return_value=True):
        result = await _cloud_only(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "teslemetry"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"access_token": "tm-token"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DIN
    assert result["data"]["connection_mode"] == "cloud" and result["data"]["fleet_site_id"] == 42
    assert result["data"]["fleet_provider"] == "teslemetry" and "host" not in result["data"]
    assert result["options"] == {"cloud_backends": "tesla_fleet"}  # the sign-in is what it runs on


# -- Reconfigure ---------------------------------------------------------------


async def test_reconfigure_stops_using_the_local_connection(hass: HomeAssistant, fake_powerwall) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, {**V1R, **ACCOUNT})
        entity_ids = {key: _eid(hass, "sensor", key) for key in ("solar_power", "battery_level")}
        result = await entry.start_reconfigure_flow(hass)
        assert "cloud_only" in result["data_schema"].schema
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "host": "192.168.1.50", "gw_pwd": "ABCDE12345", "cloud_only": True})
        assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
        await hass.async_block_till_done()
    # Nothing is forgotten: Reconfigure brings the local connection back
    # (with the gateway certificate recorded while it ran on it).
    assert entry.data == {**V1R, **ACCOUNT, "connection_mode": "cloud", "gateway_cert": CERT}
    coordinator = entry.runtime_data.coordinator
    assert coordinator.cloud_only and coordinator.data["readings_source"] == "cloud"
    assert {key: _eid(hass, "sensor", key) for key in entity_ids} == entity_ids
    assert hass.states.get(entity_ids["solar_power"]).state == "1234.4"


async def test_reconfigure_not_while_off_grid(hass: HomeAssistant, fake_powerwall) -> None:
    """Only the local connection can reconnect the house."""
    entry = await _setup(hass, {**V1R, **ACCOUNT})
    await hass.services.async_call(DOMAIN, "go_off_grid", {"confirm": True, "duration_minutes": 30}, blocking=True)
    await hass.async_block_till_done()
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "host": "192.168.1.50", "gw_pwd": "ABCDE12345", "cloud_only": True})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "cloud_only_off_grid"}
    assert entry.data["connection_mode"] == "v1r"


async def test_reconfigure_offers_it_only_with_a_cloud_backup(hass: HomeAssistant, fake_powerwall) -> None:
    for data, options in ((V1R, {}), ({**V1R, **ACCOUNT}, {"cloud_backends": "none"}), (CLOUD, {})):
        entry = MockConfigEntry(domain=DOMAIN, unique_id=f"din-{len(hass.config_entries.async_entries(DOMAIN))}",
                                data=data, options=options, minor_version=2)
        entry.add_to_hass(hass)
        result = await entry.start_reconfigure_flow(hass)
        assert "cloud_only" not in result["data_schema"].schema, (data, options)
        hass.config_entries.flow.async_abort(result["flow_id"])


async def test_reconfigure_adds_a_local_connection(hass: HomeAssistant, fake_gateway) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=CLOUD, minor_version=2)
    entry.add_to_hass(hass)
    with patch(SETUP, return_value=True):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": WIFI["host"], "gw_pwd": WIFI["gw_pwd"]})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data["connection_mode"] == "wifi" and entry.data["host"] == WIFI["host"]
    assert entry.data["owners_email"] == ACCOUNT["owners_email"]  # the sign-in stays, as the cloud backup


async def test_reauth_is_a_fleet_api_sign_in(hass: HomeAssistant) -> None:
    """Home Assistant asks when Tesla refuses the refresh token: a cloud-only
    entry has no password or key to offer instead."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, minor_version=2,
                            data={"connection_mode": "cloud", **TESLEMETRY}, options={"cloud_backends": "tesla_fleet"})
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "fleet_signin"
    assert result["menu_options"] == ["fleet_oauth", "teslemetry"]


# -- options -------------------------------------------------------------------


async def test_options_keep_one_cloud_backup(hass: HomeAssistant, fake_powerwall, fleet) -> None:
    with patch.object(FakePowerwall, "_site_power", _live):
        entry = await _setup(hass, CLOUD)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        # The only backup can't be unlinked; no key or local-only choices.
        assert result["menu_options"] == ["settings", "mqtt", "cloud_backup", "fleet_signin"]
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "cloud_backup"})
        choices = result["data_schema"].schema["cloud_backends"].config["options"]
        assert choices == ["owner_api"]
        await hass.config_entries.async_unload(entry.entry_id)

        both = await _setup_fleet(hass, {**CLOUD, **TESLEMETRY}, "owner_then_fleet")
        result = await hass.config_entries.options.async_init(both.entry_id)
        assert "unlink_account" in result["menu_options"]  # one of two can go
