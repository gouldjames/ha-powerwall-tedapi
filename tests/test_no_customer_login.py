"""2.10.0 (#23): a signed connection that never logs in as the customer, for
a gateway that refuses the login. It runs on the key and the gateway's DIN
alone (aiopytedapi 0.3.2). The gateway gives its lifetime energy counters
only with the login, so the sensors made from them aren't created."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi import config_flow, tesla_cloud
from custom_components.tesla_tedapi.client import local_kwargs
from custom_components.tesla_tedapi.const import DOMAIN
from custom_components.tesla_tedapi.diagnostics import async_get_config_entry_diagnostics

from .conftest import DIN, FakePowerwall, FakeTedapi, local
from .test_config_flow import CLOUD, PWD, SETUP
from .test_storm import V1R, _eid, _refresh, _setup

NO_LOGIN = {**V1R, "gw_pwd": "", "customer_login": False}
WIFI = "192.168.91.1"
UPLOAD = {"key_file": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "cloud_backup": False}


def test_client_arguments() -> None:
    kwargs = local_kwargs("v1r", "192.168.1.50", "", "/k", customer_login=False, din=DIN)
    assert kwargs == {"host": "192.168.1.50", "password": "", "customer_login": False, "din": DIN,
                      "rsa_key_path": "/k"}
    # The gateway password stays for the Powerwall's own Wi-Fi (followers), never as a login.
    kwargs = local_kwargs("v1r", "192.168.1.50", PWD, "/k", wifi_host=WIFI, full_login=True, customer_pwd="x",
                          customer_login=False, din=DIN)
    assert kwargs["password"] == "" and kwargs["gw_pwd"] == PWD and kwargs["wifi_host"] == WIFI
    # With the login, and on the Wi-Fi password connection: as before.
    assert "customer_login" not in local_kwargs("v1r", "192.168.1.50", PWD, "/k")
    assert "customer_login" not in local_kwargs("wifi", WIFI, PWD, "", customer_login=False, din=DIN)


# -- running -------------------------------------------------------------------


async def test_runs_on_the_key_and_the_din(hass: HomeAssistant, fake_powerwall, fake_gateway) -> None:
    entry = await _setup(hass, NO_LOGIN)
    coordinator = entry.runtime_data.coordinator
    assert coordinator.customer_login is False and not coordinator.counters_supported
    kwargs = local(fake_powerwall).kwargs
    assert kwargs["customer_login"] is False and kwargs["din"] == DIN and kwargs["password"] == ""
    assert "gw_pwd" not in kwargs
    assert fake_gateway.logins == []
    # The network status and the like use the key and the DIN too.
    signed = [c for c in FakeTedapi.instances if c.signed_connection]
    assert signed and all(c.password is None and c.din == DIN for c in signed)

    # Readings, alerts, flows, settings and the signed buttons: as with the login.
    assert hass.states.get(_eid(hass, "sensor", "solar_power")).state == "3000.0"
    assert hass.states.get(_eid(hass, "sensor", "flow_solar_to_home")) is not None
    assert hass.states.get(_eid(hass, "button", "stop_dispatch")) is not None
    assert hass.states.get(_eid(hass, "number", "backup_reserve")).state == "20.0"
    # Nothing made from the energy counters.
    for key in ("grid_energy_imported", "home_energy_consumed_today", "battery_energy_charged_net",
                "grid_counter_check", "own_use_energy", "battery_round_trip_efficiency"):
        assert _eid(hass, "sensor", key) is None, key
    health = hass.states.get(_eid(hass, "sensor", "setup_health"))
    assert health.state == "ok"
    assert set(health.attributes["checks"]) == {"signed_connection", "gateway_reachable"}
    assert (await async_get_config_entry_diagnostics(hass, entry))["customer_login"] is False


async def test_with_the_login_nothing_changes(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, V1R)
    assert entry.runtime_data.coordinator.customer_login and entry.runtime_data.coordinator.counters_supported
    assert "customer_login" not in local(fake_powerwall).kwargs
    assert _eid(hass, "sensor", "grid_energy_imported") is not None
    assert (await async_get_config_entry_diagnostics(hass, entry))["customer_login"] is True


async def test_counters_read_before_are_dropped(hass: HomeAssistant, fake_powerwall) -> None:
    """An entry switched to the connection without the login: the counters
    it read before must not stay, frozen, in what it publishes."""
    entry = await _setup(hass, V1R)
    assert entry.runtime_data.coordinator.data["energy"]["grid_energy_imported"] == 1000.0
    hass.config_entries.async_update_entry(entry, data={**V1R, "customer_login": False})
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinator
    assert coordinator.customer_login is False
    assert set(coordinator.data["energy"].values()) == {None}
    assert coordinator._energy_last == {}
    assert coordinator.flows.own_use == 0.0


async def test_a_gateway_that_wants_the_login_asks_for_the_password(hass: HomeAssistant, fake_powerwall,
                                                                    fake_gateway) -> None:
    """It answers "log in first": Home Assistant asks for the password, and
    one the gateway takes turns the login on."""
    entry = await _setup(hass, NO_LOGIN)
    FakePowerwall.login_required = True
    for _ in range(3):
        await _refresh(hass, entry)
    assert fake_gateway.logins == []  # no login was tried to find out
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == SOURCE_REAUTH
    FakePowerwall.login_required = False
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {"next_step_id": "reauth_password"})
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"gw_pwd": PWD})
    assert result["reason"] == "reauth_successful"
    assert "customer_login" not in entry.data and entry.data["gw_pwd"] == PWD


async def test_a_refused_key_and_no_answer_are_told_apart(hass: HomeAssistant, fake_powerwall, fake_gateway) -> None:
    entry = await _setup(hass, NO_LOGIN)
    coordinator = entry.runtime_data.coordinator
    assert coordinator._classify_failure(True) == "key"
    assert coordinator._classify_failure(False) == "network"
    assert coordinator._classify_failure(None, True) == "password"
    assert fake_gateway.logins == []


# -- setting up ----------------------------------------------------------------


async def _gateway_step(hass: HomeAssistant, host: str = "192.168.1.50", **extra):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "gateway"})
    assert "no_customer_login" in result["data_schema"].schema
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host, "gw_pwd": PWD, "wifi_host": "", **extra})


async def test_setup_with_an_uploaded_key_asks_for_the_din(hass: HomeAssistant, fake_gateway, fake_powerwall,
                                                           tmp_path) -> None:
    fake_gateway.customer = "ChangedByTheInstaller"  # the login would be refused
    key = tmp_path / "k.pem"
    key.write_text("x")
    result = await _gateway_step(hass, no_customer_login=True, customer_password="ignored")
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "access"
    assert result["menu_options"] == ["register", "key_upload"]
    assert fake_gateway.logins == []
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "key_upload"})
    with patch.object(config_flow, "_store_key", return_value=str(key)), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], UPLOAD)
        # Nothing gave the gateway's DIN: asked for.
        assert result["type"] is FlowResultType.FORM and result["step_id"] == "din"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"din": f" {DIN} "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DIN
    data = result["data"]
    assert data["connection_mode"] == "v1r" and data["customer_login"] is False
    assert data["customer_password"] == "" and data["gw_pwd"] == PWD and "no_customer_login" not in data
    # The check read the gateway with the key and the DIN, and never logged in.
    kwargs = local(fake_powerwall).kwargs
    assert kwargs["customer_login"] is False and kwargs["din"] == DIN and kwargs["password"] == ""
    assert fake_gateway.logins == []


async def test_setup_registering_a_key_takes_the_din_from_tesla(hass: HomeAssistant, fake_gateway, fake_powerwall,
                                                                tmp_path) -> None:
    login = tesla_cloud.LoginStart("https://auth.tesla.com/x", "verifier", "state1")
    (tmp_path / "k.pem").write_text("x")
    with (
        patch(f"{CLOUD}.start_login", return_value=login),
        patch(f"{CLOUD}.exchange_code", return_value={"access_token": "at", "refresh_token": "rt"}),
        patch(f"{CLOUD}.token_email", return_value="owner@example.com"),
        patch(f"{CLOUD}.energy_sites", return_value=[tesla_cloud.EnergySite(42, DIN, "Home")]),
        patch(f"{CLOUD}.save_token"), patch(f"{CLOUD}.save_site"),
        patch(f"{CLOUD}.ensure_rsa_key", return_value=(str(tmp_path / "k.pem"), b"pub")),
        patch(f"{CLOUD}.register_key", return_value=tesla_cloud.KEY_VERIFIED),
        patch(SETUP, return_value=True),
    ):
        result = await _gateway_step(hass, no_customer_login=True)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "register"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "login"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"callback": "tesla://auth/callback?code=abc&state=state1"})
        assert result["type"] is FlowResultType.MENU and result["step_id"] == "keep_signin"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "local_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DIN and result["data"]["customer_login"] is False
    assert local(fake_powerwall).kwargs["din"] == DIN and fake_gateway.logins == []


async def test_setup_after_a_refused_login_on_the_powerwalls_wifi(hass: HomeAssistant, fake_gateway,
                                                                  fake_powerwall, tmp_path) -> None:
    """The Wi-Fi took the gateway password and gave the DIN: the signed
    connection without the login is offered beside the Wi-Fi password one."""
    fake_gateway.customer, fake_gateway.wifi = "SomethingElse", PWD
    key = tmp_path / "k.pem"
    key.write_text("x")
    result = await _gateway_step(hass, host=WIFI)
    assert result["step_id"] == "wifi_only" and result["menu_options"] == ["wifi", "no_login", "gateway"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "no_login"})
    assert result["step_id"] == "access" and result["menu_options"] == ["register", "key_upload"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "key_upload"})
    with patch.object(config_flow, "_store_key", return_value=str(key)), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], UPLOAD)
    assert result["type"] is FlowResultType.CREATE_ENTRY  # no DIN question
    assert result["data"]["customer_login"] is False and result["data"]["host"] == WIFI
    assert local(fake_powerwall).kwargs["din"] == DIN


async def test_setup_says_when_the_gateway_wants_the_login(hass: HomeAssistant, fake_gateway, fake_powerwall,
                                                           tmp_path) -> None:
    key = tmp_path / "k.pem"
    key.write_text("x")
    FakePowerwall.login_required = True
    result = await _gateway_step(hass, no_customer_login=True)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "key_upload"})
    with patch.object(config_flow, "_store_key", return_value=str(key)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], UPLOAD)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"din": DIN})
    assert result["step_id"] == "connect_failed" and result["errors"] == {"base": "customer_login_required"}
    # Back to the gateway step, with the box still ticked.
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "gateway"
    field = next(k for k in result["data_schema"].schema if k == "no_customer_login")
    assert field.default() is True


async def test_setup_checks_the_password_at_the_wifi_fallback(hass: HomeAssistant, fake_gateway) -> None:
    """Without the login nothing else would check the gateway password."""
    fake_gateway.wifi = "OTHERPASSWORD"
    result = await _gateway_step(hass, no_customer_login=True, wifi_host=WIFI)
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"gw_pwd": "wifi_fallback_password_refused"}
    fake_gateway.wifi = PWD
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.168.1.50", "gw_pwd": PWD, "wifi_host": WIFI, "no_customer_login": True})
    assert result["step_id"] == "access"


# -- Reconfigure ---------------------------------------------------------------


async def test_reconfigure_turns_the_login_off_and_on(hass: HomeAssistant, fake_gateway, fake_powerwall,
                                                      tmp_path) -> None:
    key = tmp_path / "key.pem"
    key.write_text("x")
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, minor_version=2,
                            data={**V1R, "rsa_key_path": str(key), "customer_password": "old"})
    entry.add_to_hass(hass)
    form = {"host": "192.168.1.50", "gw_pwd": PWD, "rsa_key_path": str(key)}
    with patch(SETUP, return_value=True):
        result = await entry.start_reconfigure_flow(hass)
        field = next(k for k in result["data_schema"].schema if k == "no_customer_login")
        assert field.default() is False
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {**form, "customer_password": "old", "no_customer_login": True})
        assert result["reason"] == "reconfigure_successful"
        assert entry.data["customer_login"] is False and entry.data["customer_password"] == ""
        assert local(fake_powerwall).kwargs["customer_login"] is False and fake_gateway.logins == []

        # Shown ticked next time; unticked, the login is used again.
        result = await entry.start_reconfigure_flow(hass)
        field = next(k for k in result["data_schema"].schema if k == "no_customer_login")
        assert field.default() is True
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {**form, "no_customer_login": False})
    assert result["reason"] == "reconfigure_successful"
    assert "customer_login" not in entry.data and fake_gateway.logins


async def test_reconfigure_says_when_the_gateway_wants_the_login(hass: HomeAssistant, fake_gateway, fake_powerwall,
                                                                 tmp_path) -> None:
    key = tmp_path / "key.pem"
    key.write_text("x")
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, minor_version=2, data={**V1R, "rsa_key_path": str(key)})
    entry.add_to_hass(hass)
    FakePowerwall.login_required = True
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "host": "192.168.1.50", "gw_pwd": PWD, "rsa_key_path": str(key), "no_customer_login": True})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "customer_login_required"}
    # An answer without the config isn't a connection either.
    FakePowerwall.login_required = False
    with patch.object(FakePowerwall, "_config", lambda self, force=False: {}):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {
            "host": "192.168.1.50", "gw_pwd": PWD, "rsa_key_path": str(key), "no_customer_login": True})
    assert result["errors"] == {"base": "cannot_connect"}
    assert "customer_login" not in entry.data
