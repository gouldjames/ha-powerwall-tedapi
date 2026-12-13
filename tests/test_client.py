"""The local client: its arguments, and aiopytedapi's Powerwall called from
the coordinator's worker threads (2.10.0: it replaced pypowerwall)."""
from __future__ import annotations

import asyncio
import inspect
from unittest.mock import patch

import aiopytedapi
from aiopytedapi import KeyNotAuthorizedError, KeyPendingVerificationError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tesla_tedapi import client, config_flow
from custom_components.tesla_tedapi.const import DOMAIN

from .conftest import DIN, REAL_LOAD_KEY, local

PWD = "ABCDE12345"
V1R = {"connection_mode": "v1r", "host": "192.168.1.50", "wifi_host": "192.168.91.1",
       "rsa_key_path": "/tmp/key.pem", "gw_pwd": PWD, "scan_interval": 30}
CONFIG = {"vin": DIN, "default_real_mode": "self_consumption",
          "site_info": {"backup_reserve_percent": 24.0, "customer_preferred_export_rule": "pv_only",
                        "disallow_charge_from_grid_with_solar_installed": True}}


async def _setup(hass: HomeAssistant, data: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DIN, data=data, title="Powerwall")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _key_file(tmp_path) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    path = tmp_path / "key.pem"
    path.write_bytes(rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    return str(path)


def test_local_kwargs() -> None:
    # Signed, with a Wi-Fi fallback at another address: fail over to it.
    kwargs = client.local_kwargs("v1r", "192.168.1.50", PWD, "/k.pem", wifi_host="192.168.91.1", cache_seconds=5)
    assert kwargs == {
        "host": "192.168.1.50", "password": "", "cache_seconds": 5, "gw_pwd": PWD, "rsa_key_path": "/k.pem",
        "wifi_host": "192.168.91.1", "wifi_v1r_fallback": True}
    # The connection check answers for the gateway address alone.
    check = client.local_kwargs("v1r", "192.168.1.50", PWD, "/k.pem", wifi_host="192.168.91.1", fallback=False)
    assert "wifi_host" not in check and "wifi_v1r_fallback" not in check and "cache_seconds" not in check
    # A Backup Gateway 1 logs in with the full password (signed only).
    assert client.local_kwargs("v1r", "h", PWD, "/k.pem", full_login=True)["password"] == PWD
    assert client.local_kwargs("wifi", "h", PWD, "", full_login=True)["password"] == ""
    # Signed over the Powerwall's own Wi-Fi: followers are read there, no failover.
    own = client.local_kwargs("v1r", "192.168.91.1", PWD, "/k.pem")
    assert own["wifi_host"] == "192.168.91.1" and "wifi_v1r_fallback" not in own
    assert "wifi_host" not in client.local_kwargs("v1r", "192.168.91.1", "", "/k.pem")
    assert "gw_pwd" not in client.local_kwargs("v1r", "h", "", "/k.pem")
    # Password only: no key, no fallback.
    wifi = client.local_kwargs("wifi", "192.168.91.1", PWD, "/k.pem", wifi_host="10.0.0.2")
    assert wifi["gw_pwd"] == PWD and not {"rsa_key_path", "wifi_host", "wifi_v1r_fallback"} & set(wifi)
    assert client.local_kwargs("wifi", "h", "", "")["gw_pwd"] == ""


def test_the_library_has_every_call_and_argument() -> None:
    """The tests run against a fake: what the integration calls and passes
    must exist in the aiopytedapi the manifest asks for."""
    for name in client.CALLS:
        assert inspect.iscoroutinefunction(getattr(aiopytedapi.Powerwall, name)), name
    takes = set(inspect.signature(aiopytedapi.Powerwall.__init__).parameters)
    every = client.local_kwargs("v1r", "host", "password", "key", full_login=True, wifi_host="wifi", cache_seconds=1)
    assert set(every) - {"rsa_key_path"} <= takes and "key" in takes
    assert "confirm" in inspect.signature(aiopytedapi.Powerwall.go_off_grid).parameters
    assert "duration_seconds" in inspect.signature(aiopytedapi.Powerwall.schedule_max_backup).parameters


async def test_the_connection_check_and_polling_use_the_same_arguments(
        hass: HomeAssistant, fake_powerwall, tmp_path) -> None:
    key = tmp_path / "k.pem"
    key.write_text("x")
    await hass.async_add_executor_job(config_flow._probe, hass, "v1r", "192.168.1.50", PWD, str(key))
    checked = dict(local(fake_powerwall).kwargs)
    entry = await _setup(hass, {**V1R, "rsa_key_path": str(key)})
    assert entry.state is ConfigEntryState.LOADED
    polled = dict(local(fake_powerwall).kwargs)
    # Polling adds its cache time and the Wi-Fi fallback; nothing else differs.
    assert set(polled) - set(checked) == {"cache_seconds", "wifi_host", "wifi_v1r_fallback"}
    assert all(checked[k] == polled[k] for k in checked)


async def test_calls_run_on_the_event_loop_and_wait(hass: HomeAssistant, fake_powerwall) -> None:
    pw = await hass.async_add_executor_job(
        lambda: client.LocalPowerwall(hass, **client.local_kwargs("v1r", "192.168.1.50", PWD, "/k.pem")))
    assert pw.tedapi_mode == "v1r" and pw.lan_failed is False and pw.key_refused is False
    assert await hass.async_add_executor_job(pw.din) == DIN
    assert await hass.async_add_executor_job(pw.poll, "/api/meters/aggregates")
    assert (await hass.async_add_executor_job(pw.get_config))["site_info"]["backup_reserve_percent"] == 24.0
    # Never from the event loop itself, and only the calls the integration makes.
    with pytest.raises(RuntimeError, match="worker thread"):
        pw.din()
    with pytest.raises(AttributeError):
        pw.set_operation  # noqa: B018

    # The gateway refuses the key: remembered for the failure's cause.
    fake_powerwall.v1r_flags = {"key_unknown": True, "pending_verification": False}
    with pytest.raises(KeyNotAuthorizedError):
        await hass.async_add_executor_job(pw.level)
    assert pw.key_refused is True


async def test_a_key_waiting_for_confirmation_is_a_refused_key(hass: HomeAssistant, fake_powerwall) -> None:
    pw = await hass.async_add_executor_job(
        lambda: client.LocalPowerwall(hass, **client.local_kwargs("v1r", "192.168.1.50", PWD, "/k.pem")))
    fake_powerwall.v1r_flags = {"key_unknown": False, "pending_verification": True}
    with pytest.raises(KeyPendingVerificationError):
        await hass.async_add_executor_job(pw.get_config)
    assert pw.key_refused is True


async def test_a_gateway_that_never_answers_times_out(hass: HomeAssistant, fake_powerwall) -> None:
    pw = await hass.async_add_executor_job(
        lambda: client.LocalPowerwall(hass, **client.local_kwargs("wifi", "192.168.91.1", PWD, "")))
    cancelled = []

    async def hang(self, force: bool = False):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    with patch.object(type(pw._pw), "get_config", hang), patch.object(client, "RUN_TIMEOUT", 0.05), \
            pytest.raises(TimeoutError):
        await hass.async_add_executor_job(pw.get_config)
    await asyncio.sleep(0)
    assert cancelled == [1]  # the request is given up, not left running
    assert pw.key_refused is False


async def test_with_the_library_itself(hass: HomeAssistant, tmp_path) -> None:
    """aiopytedapi's own Powerwall behind the client (its requests to the
    gateway replaced): the arguments are taken, a key file is read, and the
    calls give what the coordinator reads."""
    written = []

    async def get_config(self):
        return CONFIG

    async def update_config(self, updates):
        written.append(dict(updates))
        return CONFIG

    with patch.object(client, "Powerwall", aiopytedapi.Powerwall), patch.object(client, "load_key", REAL_LOAD_KEY), \
            patch.object(aiopytedapi.TedapiClient, "get_config", get_config), \
            patch.object(aiopytedapi.TedapiClient, "update_config", update_config):
        signed = await hass.async_add_executor_job(lambda: client.LocalPowerwall(hass, **client.local_kwargs(
            "v1r", "192.168.1.50", PWD, _key_file(tmp_path), wifi_host="192.168.91.1", cache_seconds=4)))
        assert signed.tedapi_mode == "v1r" and signed.lan_failed is False
        run = hass.async_add_executor_job
        assert await run(signed.get_mode) == "self_consumption"
        assert await run(signed.get_reserve) == 20.0  # the Tesla app's scale
        assert await run(signed.get_grid_charging) is False
        assert await run(signed.get_grid_export) == "pv_only"
        assert (await run(signed.get_config))["vin"] == DIN
        assert await run(signed.set_grid_export, "battery_ok") is True
        assert await run(signed.write_config, {"site_info.on_grid_solar_curtailment_enabled": True})
        assert written == [{"site_info.customer_preferred_export_rule": "battery_ok"},
                           {"site_info.on_grid_solar_curtailment_enabled": True}]

        wifi = await hass.async_add_executor_job(
            lambda: client.LocalPowerwall(hass, **client.local_kwargs("wifi", "192.168.91.1", PWD, "")))
        assert wifi.tedapi_mode == "full"
        # No password at all: the library refuses to start.
        with pytest.raises(ValueError, match="password"):
            await hass.async_add_executor_job(
                lambda: client.LocalPowerwall(hass, **client.local_kwargs("wifi", "192.168.91.1", "", "")))
