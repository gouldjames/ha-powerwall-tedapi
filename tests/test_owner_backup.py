"""The Owner API cloud backup's own client (2.10.0: aiopytedapi's site client
on the event loop, called from worker threads), with the token renewed
before it expires (2.3.1) and saved in the token cache."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from unittest.mock import patch

from aiopytedapi import cloud as tesla
from homeassistant.core import HomeAssistant
import httpx
import pytest

from custom_components.tesla_tedapi import client
from custom_components.tesla_tedapi.cloud import CloudBackend, OwnerBackup
from custom_components.tesla_tedapi.const import OWNER_RENEW_SECONDS

from .conftest import DIN, REAL_LOAD_TOKEN, REAL_SITE_CLIENT, TARIFF, FakeHttp
from .test_storm import ACCOUNT, V1R, _setup

EMAIL = "owner@example.com"
SITE = 42


class Tesla:
    """Tesla's servers: the Owner API for one site, and the token endpoint."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict | None]] = []
        self.sites = [{"energy_site_id": SITE, "gateway_id": DIN, "site_name": "Home", "resource_type": "battery"}]
        self.info = {
            "default_real_mode": "self_consumption", "backup_reserve_percent": 20,
            "user_settings": {"storm_mode_enabled": True},
            "components": {"disallow_charge_from_grid_with_solar_installed": True,
                           "customer_preferred_export_rule": "pv_only", "non_export_configured": True,
                           "storm_mode_capable": True},
        }
        self.live = {"solar_power": 1200, "storm_mode_active": False}
        self.refresh_fails = False
        self.clients: list[httpx.AsyncClient] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content and request.method == "POST" \
            and "json" in request.headers.get("content-type", "") else None
        self.requests.append((request.method, path.rsplit("/", 1)[-1], body))
        if request.url.host == "auth.tesla.com":
            if self.refresh_fails:
                return httpx.Response(401, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": "new-access", "refresh_token": "new-refresh",
                                             "expires_in": 28800, "token_type": "Bearer"})
        if path.endswith("/products"):
            return httpx.Response(200, json={"response": self.sites})
        if path.endswith("/site_info"):
            return httpx.Response(200, json={"response": self.info})
        if path.endswith("/live_status"):
            return httpx.Response(200, json={"response": self.live})
        if path.endswith("/tariff_rate"):
            return httpx.Response(200, json={"response": TARIFF})
        return httpx.Response(200, json={"response": {"code": 201, "message": "Updated"}})

    @property
    def posts(self) -> list[tuple[str, dict | None]]:
        return [(name, body) for method, name, body in self.requests if method == "POST"]


@pytest.fixture
def tesla_server():
    server = Tesla()

    async def open_client(**kwargs):
        server.clients.append(httpx.AsyncClient(transport=httpx.MockTransport(server)))
        return server.clients[-1]

    with patch("aiopytedapi.cloud.EnergySiteClient", REAL_SITE_CLIENT), \
            patch("aiopytedapi.cloud.load_token", REAL_LOAD_TOKEN), \
            patch("aiopytedapi.cloud.open_client", open_client):
        yield server


def _save(folder, expires_in: float = 8 * 3600, refresh_token: str = "refresh") -> None:
    tesla.save_token(str(folder / ".pypowerwall.auth"), EMAIL, tesla.OwnerToken(
        access_token="access", refresh_token=refresh_token, expires_at=int(time.time() + expires_in)))


async def _owner(hass: HomeAssistant, folder, site_id: int | None = SITE) -> OwnerBackup:
    return await hass.async_add_executor_job(OwnerBackup(hass, str(folder), EMAIL, site_id).connect)


async def test_reads_and_writes(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path)
    owner = await _owner(hass, tmp_path)
    run = hass.async_add_executor_job

    assert await run(owner.get_mode) == "self_consumption"
    assert await run(owner.get_reserve) == 20.0
    assert await run(owner.get_grid_charging) is False
    # The rule itself: non_export_configured stays true on sites that export.
    assert await run(owner.get_grid_export) == "pv_only"
    extras = await run(owner.get_extras)
    assert extras["storm_watch"] is True and extras["storm_active"] is False
    assert (await run(owner.get_live))["solar_power"] == 1200
    assert (await run(owner.get_tariff))["code"] == TARIFF["code"]

    assert await run(owner.set_mode, "backup")
    assert await run(owner.set_reserve, 30.0)
    assert await run(owner.set_grid_charging, True)
    assert await run(owner.set_grid_export, "battery_ok")
    assert await run(owner.set_storm_watch, False)
    assert await run(owner.set_off_grid_reserve, 15)
    assert await run(owner.set_tariff, {"tariff_content_v2": {"code": "X"}})
    assert tesla_server.posts == [
        ("operation", {"default_real_mode": "backup"}),
        ("backup", {"backup_reserve_percent": 30}),
        ("grid_import_export", {"disallow_charge_from_grid_with_solar_installed": False}),
        ("grid_import_export", {"customer_preferred_export_rule": "battery_ok"}),
        ("storm_mode", {"enabled": False}),
        ("off_grid_vehicle_charging_reserve", {"off_grid_vehicle_charging_reserve_percent": 15}),
        ("time_of_use_settings", {"tou_settings": {"tariff_content_v2": {"code": "X"}}}),
    ]


async def test_settings_tesla_does_not_report(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path)
    tesla_server.info = {"id": "site"}
    owner = await _owner(hass, tmp_path)
    assert await hass.async_add_executor_job(owner.get_grid_export) is None
    assert await hass.async_add_executor_job(owner.get_reserve) is None
    tesla_server.info = {}
    owner._site.invalidate_cache()
    assert await hass.async_add_executor_job(owner.get_grid_charging) is None
    assert await hass.async_add_executor_job(owner.get_extras) == {}


async def test_site_from_the_shared_file(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    """An entry made before 2.2 has no site of its own: the folder's file."""
    _save(tmp_path)
    tesla_server.sites.insert(0, {"energy_site_id": 7, "gateway_id": "other", "site_name": "Shed"})
    (tmp_path / ".pypowerwall.site").write_text(str(SITE))
    owner = await _owner(hass, tmp_path, None)
    assert owner._site.site_id == SITE


async def test_a_refused_sign_in_closes_its_connection(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    with pytest.raises(tesla.CloudTokenMissingError):
        await _owner(hass, tmp_path)
    assert tesla_server.clients == []

    _save(tmp_path)
    tesla_server.sites = []
    with pytest.raises(tesla.CloudError):
        await _owner(hass, tmp_path)
    await hass.async_block_till_done()
    assert tesla_server.clients[-1].is_closed


async def test_dropping_the_backup_closes_its_connection(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path)
    backend = CloudBackend("owner_api", OwnerBackup(hass, str(tmp_path), EMAIL, SITE).connect)
    await hass.async_add_executor_job(backend.get_client)
    assert not tesla_server.clients[0].is_closed
    await hass.async_add_executor_job(backend.drop)
    await hass.async_block_till_done()
    assert tesla_server.clients[0].is_closed and backend.client is None
    backend.drop()  # nothing to close


async def test_renews_only_near_expiry(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path, OWNER_RENEW_SECONDS + 600)
    fresh = await _owner(hass, tmp_path)
    assert await hass.async_add_executor_job(fresh.renew_token) is False
    assert not [r for r in tesla_server.requests if r[1] == "token"]

    _save(tmp_path, OWNER_RENEW_SECONDS - 600)
    due = await _owner(hass, tmp_path)
    assert await hass.async_add_executor_job(due.renew_token) is True
    assert await hass.async_add_executor_job(due.renew_token) is False  # now fresh
    assert len([r for r in tesla_server.requests if r[1] == "token"]) == 1
    # Saved for the next start, in the cache pypowerwall's cloud mode used.
    saved = json.loads((tmp_path / ".pypowerwall.auth").read_text())[EMAIL]["sso"]
    assert saved["access_token"] == "new-access" and saved["refresh_token"] == "new-refresh"


async def test_backend_renews_before_each_use(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path, 60)
    backend = CloudBackend("owner_api", OwnerBackup(hass, str(tmp_path), EMAIL, SITE).connect)
    await hass.async_add_executor_job(backend.get_client)
    await hass.async_add_executor_job(backend.get_client)  # now fresh: no second refresh
    assert len([r for r in tesla_server.requests if r[1] == "token"]) == 1


async def test_failed_renewal_waits_before_trying_again(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path, 60)
    owner = await _owner(hass, tmp_path)
    tesla_server.refresh_fails = True
    assert await hass.async_add_executor_job(owner.renew_token) is False
    assert await hass.async_add_executor_job(owner.renew_token) is False
    assert len([r for r in tesla_server.requests if r[1] == "token"]) == 1  # not again until OWNER_RENEW_RETRY_SECONDS
    owner._renew_after = 0
    tesla_server.refresh_fails = False
    assert await hass.async_add_executor_job(owner.renew_token) is True


async def test_a_token_that_cannot_be_saved_is_reported(hass: HomeAssistant, tmp_path, tesla_server, caplog) -> None:
    _save(tmp_path, 60)
    owner = await _owner(hass, tmp_path)

    async def full_disk(*args, **kwargs):
        raise OSError("No space left on device")

    with patch("aiopytedapi.cloud.save_token_async", full_disk), caplog.at_level(logging.WARNING):
        assert await hass.async_add_executor_job(owner.renew_token) is True
    assert "could not be saved" in caplog.text
    assert await hass.async_add_executor_job(owner.get_mode) == "self_consumption"  # with the new token


async def test_no_answer_in_time(hass: HomeAssistant, tmp_path, tesla_server) -> None:
    _save(tmp_path)
    owner = await _owner(hass, tmp_path)

    async def slow() -> None:
        await asyncio.sleep(30)

    with patch("custom_components.tesla_tedapi.cloud.RUN_TIMEOUT", 0.05), \
            pytest.raises(tesla.CloudConnectionError, match="in time"):
        await hass.async_add_executor_job(owner._run, slow())


async def test_never_waits_on_the_event_loop(hass: HomeAssistant) -> None:
    async def call() -> None:
        raise AssertionError("not run")

    with pytest.raises(RuntimeError, match="worker thread"):
        client.wait_for(hass, call(), 1)


async def test_unloading_the_entry_closes_its_connection(hass: HomeAssistant, fake_powerwall) -> None:
    entry = await _setup(hass, {**V1R, **ACCOUNT})
    assert entry.runtime_data.coordinator.backends[0].client is not None and FakeHttp.closed == 0
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert FakeHttp.closed == 1
