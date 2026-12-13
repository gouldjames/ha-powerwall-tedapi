"""The local client: aiopytedapi's Powerwall for the coordinator's worker
threads, and one place for its arguments.

aiopytedapi is async and runs on Home Assistant's event loop with its own
session. The coordinator reads and writes in worker threads: each call here
is sent to the event loop and waited for.
"""
from __future__ import annotations

import asyncio
import functools
import threading
from typing import Any

from aiopytedapi import KeyNotAuthorizedError, Powerwall
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DEFAULT_HOST_WIFI, MODE_V1R
from .extras import load_key

# How long a call waits for the gateway: a full read is several requests,
# each with the library's own timeout.
RUN_TIMEOUT = 60


def wait_for(hass: HomeAssistant, coro: Any, timeout: float) -> Any:
    """Run an aiopytedapi call on the event loop and wait for it, from a
    worker thread only: waiting on the loop's own thread would freeze it.
    Raises TimeoutError when it takes longer than timeout seconds."""
    if threading.get_ident() == hass.loop_thread_id:
        coro.close()
        raise RuntimeError("called from the event loop, not a worker thread")
    future = asyncio.run_coroutine_threadsafe(coro, hass.loop)
    try:
        return future.result(timeout)
    except TimeoutError:
        future.cancel()
        raise


def local_kwargs(mode: str, host: str, gw_pwd: str, rsa_key_path: str, *,
                 full_login: bool = False, wifi_host: str = "", cache_seconds: int | None = None,
                 fallback: bool = True, customer_pwd: str = "", customer_login: bool = True,
                 din: str = "") -> dict[str, Any]:
    """Arguments for the local client (LocalPowerwall), for setup's
    connection check and for polling alike.

    fallback=False leaves out the Wi-Fi fallback: the connection check must
    answer for the gateway address itself, not for the address the client
    would fail over to.

    customer_login=False (signed only): the client never logs in, and is
    given the gateway's DIN, which it would otherwise log in to ask for.
    gw_pwd then only reads follower Powerwall 3s over the Powerwall's Wi-Fi."""
    no_login = mode == MODE_V1R and not customer_login
    kwargs: dict[str, Any] = {
        "host": host,
        # A customer password the owner set is used as it is; a Backup
        # Gateway 1 logs in with the full password; otherwise the client
        # uses the last 5 characters of gw_pwd.
        "password": (customer_pwd or (gw_pwd if full_login else "")) if mode == MODE_V1R and not no_login else "",
    }
    if no_login:
        kwargs["customer_login"] = False
        kwargs["din"] = din
    if cache_seconds is not None:
        kwargs["cache_seconds"] = cache_seconds
    if gw_pwd or mode != MODE_V1R:
        kwargs["gw_pwd"] = gw_pwd
    if mode != MODE_V1R:
        return kwargs
    kwargs["rsa_key_path"] = rsa_key_path
    if not fallback:
        return kwargs
    if wifi_host and wifi_host != host:
        # After 3 failures on the home-network address, use the signed
        # connection over the Powerwall's Wi-Fi; the main host is retried later.
        kwargs["wifi_host"] = wifi_host
        kwargs["wifi_v1r_fallback"] = True
    elif host == DEFAULT_HOST_WIFI and gw_pwd:
        # The signed connection already uses the Powerwall's own Wi-Fi.
        # Follower Powerwall 3s are read through wifi_host only, and that
        # may be the same address: there is nothing to fail over to.
        kwargs["wifi_host"] = host
    return kwargs


# The calls the coordinator and the setup wizard make, by aiopytedapi's names.
CALLS = frozenset({
    "power", "poll", "level", "grid_status", "vitals", "version", "din", "status", "system_status", "alerts",
    "get_time_remaining", "get_config", "get_mode", "get_reserve", "get_grid_charging", "get_grid_export",
    "set_mode", "set_reserve", "set_grid_charging", "set_grid_export", "write_config",
    "get_backup_events", "schedule_max_backup", "cancel_max_backup", "go_off_grid", "reconnect_grid",
    "dispatch_battery_power", "resume_battery_operation",
})


class LocalPowerwall:
    """aiopytedapi's Powerwall, called from worker threads. A call the
    gateway refuses or doesn't answer raises (an aiopytedapi TedapiError, or
    TimeoutError after RUN_TIMEOUT); None means the gateway didn't report
    the value.

    Takes local_kwargs' arguments. rsa_key_path is read here (blocking)."""

    def __init__(self, hass: HomeAssistant, *, host: str, rsa_key_path: str = "", **kwargs: Any) -> None:
        self._hass = hass
        key = load_key(rsa_key_path) if rsa_key_path else None

        async def build() -> Powerwall:
            return Powerwall(async_get_clientsession(hass), host, key=key, **kwargs)

        self._pw = wait_for(hass, build(), RUN_TIMEOUT)
        # The gateway refused the key in a call: unknown, removed, or
        # registered but not confirmed yet.
        self.key_refused = False

    @property
    def tedapi_mode(self) -> str:
        """"v1r" (signed) or "full" (the gateway Wi-Fi password, read-only)."""
        return self._pw.tedapi_mode

    @property
    def lan_failed(self) -> bool:
        """Whether the signed connection has failed over to the Wi-Fi
        fallback address (the home-network address stopped answering)."""
        return bool(self._pw.lan_failed)

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        try:
            return wait_for(self._hass, getattr(self._pw, name)(*args, **kwargs), RUN_TIMEOUT)
        except KeyNotAuthorizedError:
            self.key_refused = True
            raise

    def __getattr__(self, name: str) -> Any:
        if name not in CALLS:
            raise AttributeError(name)
        return functools.partial(self._call, name)
