"""Cloud backups for settings: one per Tesla API, tried in the chosen order.

Each backup keeps its own client, cache, failure count and hourly check, so one
that stops working is reported (and skipped for reads) while the other keeps
the settings working. A failure while Tesla's server can't be reached (the
internet connection is down) is not counted: it says nothing about the sign-in."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import os
import time
from typing import Any

from aiopytedapi import cloud as tesla
from homeassistant.core import HomeAssistant

from .client import wait_for
from .const import (
    APP_HIDDEN_PCT,
    AUTH_FILE,
    BACKEND_FLEET,
    BACKEND_OWNER,
    CLOUD_AUTH_FAILURES,
    OWNER_RENEW_RETRY_SECONDS,
    OWNER_RENEW_SECONDS,
    SITE_FILE,
)

_LOGGER = logging.getLogger(__name__)

LABELS = {BACKEND_OWNER: "Owner API", BACKEND_FLEET: "Tesla Fleet"}
# How long the reachability check waits for Tesla's server.
PROBE_TIMEOUT = 5


def reachable(url: str) -> bool:
    """Whether the server at url answers at all (blocking). Any HTTP answer
    below 500 counts, even a refusal; a connection error, a timeout or a
    server error means it can't be asked right now."""
    import requests  # noqa: PLC0415

    try:
        response = requests.head(url, timeout=PROBE_TIMEOUT, allow_redirects=False)
    except requests.RequestException:
        return False
    return response.status_code < 500


@dataclass(eq=False)
class CloudBackend:
    """One cloud backup. factory builds its settings client (executor);
    writable() is false when it can read but not change settings."""

    name: str
    factory: Callable[[], Any]
    writable: Callable[[], bool] = lambda: True
    # The server it talks to, checked when a login or read fails (None: not
    # checked, every failure counts).
    server: Callable[[], str | None] = lambda: None
    client: Any = None
    failures: int = 0
    # The last failure came while its server couldn't be reached.
    offline: bool = False
    last_ok: datetime | None = None
    # (monotonic time, settings) of the last read, good or failed.
    cache: tuple[float, dict[str, Any]] | None = None
    check_at: float | None = None
    # The repair currently shown for it (its translation key), if any.
    issue: str | None = None
    # Storm Watch and other cloud-only values: (monotonic time, values), read
    # at most every extras_seconds.
    extras: tuple[float, dict[str, Any]] | None = None
    extras_seconds: float = 0
    # The site's live status: (monotonic time, values), read only when it is
    # needed (Wall Connectors, cloud readings) and at most every
    # CLOUD_LIVE_SECONDS_*.
    live: tuple[float, dict[str, Any]] | None = None
    # When that live status was read (UTC).
    live_at: datetime | None = None
    # That live status had no usable grid state (see CLOUD_GRID_RETRY_SECONDS).
    live_no_grid: bool = False
    # The name shown for it, when it isn't the backend's own (Teslemetry).
    display: str | None = None

    @property
    def label(self) -> str:
        return self.display or LABELS.get(self.name, self.name)

    @property
    def failing(self) -> bool:
        """Failed often enough that its repair is up."""
        return self.failures >= CLOUD_AUTH_FAILURES

    @property
    def ok(self) -> bool:
        """Proven by a real read (not just "no failures yet")."""
        return self.failures == 0 and self.last_ok is not None and not self.offline

    def note_ok(self, now: datetime) -> None:
        """A read or write that worked."""
        if self.offline:
            _LOGGER.info("%s answers again", self.label)
        self.failures, self.last_ok, self.offline = 0, now, False

    def note_failure(self) -> None:
        """A login or read that failed (blocking: checks the server). Counted
        toward the sign-in repair only while the server can be reached: during
        an internet outage the sign-in may well still be good."""
        url = self.server()
        if url and not reachable(url):
            if not self.offline:
                _LOGGER.info("%s can't be reached (is the internet connection down?); "
                             "not counted as a sign-in problem", self.label)
            self.offline = True
            return
        self.offline = False
        self.failures += 1

    def get_client(self) -> Any:
        if self.client is None:
            try:
                self.client = self.factory()
            except Exception:
                self.note_failure()
                raise
            # A login alone doesn't reset failures: only a read that returns
            # data does (the Owner API can log in, then reject reads).
        renew = getattr(self.client, "renew_token", None)
        if renew is not None:
            renew()
        return self.client

    def drop(self) -> None:
        """Make a new client next time (e.g. log in again)."""
        close = getattr(self.client, "close", None)
        self.client = None
        if close is not None:
            close()


def site_extras(info: dict[str, Any], user_settings: dict[str, Any], components: dict[str, Any],
                live: dict[str, Any]) -> dict[str, Any]:
    """Cloud-only site values: Storm Watch, grid services and the off-grid
    vehicle charging reserve (None when Tesla doesn't report them)."""
    return {
        "storm_watch_capable": components.get("storm_mode_capable"),
        "storm_watch": user_settings.get("storm_mode_enabled"),
        "storm_active": live.get("storm_mode_active"),
        "grid_services_enabled": components.get("grid_services_enabled"),
        "grid_services_active": live.get("grid_services_active"),
        "off_grid_reserve_supported": components.get("off_grid_vehicle_charging_reserve_supported"),
        "off_grid_reserve": info.get("off_grid_vehicle_charging_reserve_percent"),
        # How many Wall Connectors the site has (None without any): their
        # readings are only fetched when there is one.
        "wall_connectors": len(_dicts(components.get("wall_connectors"))
                               or _dicts(live.get("wall_connectors"))) or None,
    }


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def wall_connectors(live: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """{DIN: {"power" (W), "state", "fault_state"}} from the site's live
    status. The states are Tesla's own numbers, passed on as they are."""
    found: dict[str, dict[str, Any]] = {}
    for item in _dicts((live or {}).get("wall_connectors")):
        din = str(item.get("din") or "")
        if not din:
            continue
        power = item.get("wall_connector_power")
        state, fault = item.get("wall_connector_state"), item.get("wall_connector_fault_state")
        found[din] = {
            "power": round(float(power), 1) if _number(power) else None,
            "state": int(state) if _number(state) else None,
            "fault_state": int(fault) if _number(fault) else None,
        }
    return found


# Readings the site's live status can stand in for: ours -> Tesla's. The
# signs match the gateway's (battery + discharging, grid + importing), and
# percentage_charged is on the Tesla app's scale, like Battery level.
LIVE_READINGS = {
    "solar_power": "solar_power",
    "battery_power": "battery_power",
    "grid_power": "grid_power",
    "home_power": "load_power",
    "battery_level": "percentage_charged",
}
# The battery's energy in the live status (Wh), on the gateway's own scale:
# the nominal energy remaining and the full pack energy. Ours (kWh) -> Tesla's.
LIVE_ENERGY = {"battery_remaining_kwh": "energy_left", "battery_full_kwh": "total_pack_energy"}


def _live_timestamp(live: dict[str, Any]) -> datetime | None:
    stamp = (live or {}).get("timestamp")
    if isinstance(stamp, str):
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is not None:
            return parsed
    return None


def live_time(live: dict[str, Any], read_at: datetime) -> datetime:
    """The time the live status is for, bounded by when it was read."""
    return min(_live_timestamp(live) or read_at, read_at)


GRID_ISLAND_STATES = {
    "on_grid": "UP",
    "off_grid": "DOWN",  # Older Owner API response.
    "off_grid_intentional": "DOWN",
    "off_grid_unintentional": "DOWN",
}


def shown_grid_status(data: dict[str, Any]) -> str | None:
    """The gateway's grid status, or the cloud's while the gateway can't be reached."""
    return data.get("grid_status") if data.get("local_ok") else data.get("cloud_grid_status")


def live_grid_status(
    live: dict[str, Any], read_at: datetime, now: datetime, max_age: timedelta,
) -> tuple[str, str] | None:
    """The site's connection and sample time, if both are known and current.

    Tesla can report grid_status Active while the site is islanded. The
    island status describes the site's connection; it has no syncing state.
    """
    island = live.get("island_status")
    status = GRID_ISLAND_STATES.get(island) if isinstance(island, str) else None
    if status is None:
        return None
    stamp = _live_timestamp(live)
    if stamp is None or stamp - read_at > timedelta(seconds=60):
        return None
    # Allow small clock differences. Cap at the original read, even on later polls.
    stamp = min(stamp, read_at)
    if not timedelta(0) <= now - stamp <= max_age:
        return None
    return status, stamp.isoformat()


def live_readings(live: dict[str, Any]) -> dict[str, float]:
    """The readings in LIVE_READINGS that the live status has a number for.
    Home power never below 0 W, as from the gateway."""
    readings = {key: round(float(live[source]), 1) for key, source in LIVE_READINGS.items()
                if _number((live or {}).get(source))}
    if "home_power" in readings:
        readings["home_power"] = max(0.0, readings["home_power"])
    for key, source in LIVE_ENERGY.items():
        value = (live or {}).get(source)
        if _number(value) and (value > 0 or (value == 0 and key == "battery_remaining_kwh")):
            readings[key] = round(float(value) / 1000, 2)
    full, remaining = readings.get("battery_full_kwh"), readings.get("battery_remaining_kwh")
    if full and remaining is not None:
        # Above the app's 0 %, as from the gateway.
        readings["battery_usable_kwh"] = round(max(0.0, remaining - full * APP_HIDDEN_PCT / 100), 2)
    return readings


# How long a call from a worker thread waits for the Owner API: longer than
# the requests' own timeouts, with one token refresh and one retry.
RUN_TIMEOUT = 60


class OwnerBackup:
    """Settings client over the Owner API (aiopytedapi's site client), with
    the token cache pypowerwall's cloud mode used. Called from executor
    threads; the requests run on the event loop."""

    mode = "cloud"

    def __init__(self, hass: HomeAssistant, authpath: str, email: str, site_id: int | None = None) -> None:
        self._hass = hass
        self._authpath = authpath
        self._email = email
        self._site_id = site_id
        self._http: Any = None
        self._site: Any = None
        self._renew_after = 0.0

    def _run(self, coro: Any) -> Any:
        try:
            return wait_for(self._hass, coro, RUN_TIMEOUT)
        except TimeoutError as err:
            raise tesla.CloudConnectionError("the Owner API did not answer in time") from err

    def connect(self) -> OwnerBackup:
        """Sign in with the saved token and find the site. Raises when there
        is no token, or Tesla refuses it or doesn't list the site."""
        path = os.path.join(self._authpath, AUTH_FILE)
        email, token, url = tesla.load_token(path, self._email)

        async def save(new: Any) -> None:
            try:
                await tesla.save_token_async(path, email, new, url=url)
            except OSError as err:
                _LOGGER.warning("The renewed Owner API token could not be saved (%s): the sign-in is lost "
                                "at the next restart", type(err).__name__)

        self._http = self._run(tesla.open_client())
        api = tesla.OwnerApi(self._http, token, sso_base_url=url, on_token_update=save)
        # This entry's site; the shared .pypowerwall.site file is only a
        # fallback for entries made before 2.2.
        site_id = self._site_id or tesla.read_site_file(os.path.join(self._authpath, SITE_FILE))
        self._site = tesla.EnergySiteClient(api, site_id=site_id)
        try:
            self._run(self._site.connect())
        except Exception:
            self.close()
            raise
        return self

    def close(self) -> None:
        """Close the connection to Tesla (from any thread, without waiting)."""
        http, self._http = self._http, None
        if http is not None:
            self._hass.loop.call_soon_threadsafe(lambda: self._hass.async_create_task(http.aclose()))

    def renew_token(self) -> bool:
        """Refresh the access token when it expires within OWNER_RENEW_SECONDS,
        so no call gets HTTP 401 for it first. True if it was refreshed; a
        failure is only logged, as a call that gets HTTP 401 still refreshes."""
        if time.monotonic() < self._renew_after:
            return False
        try:
            renewed = bool(self._run(self._site.api.refresh_if_expiring(OWNER_RENEW_SECONDS)))
        except Exception as err:  # noqa: BLE001
            self._renew_after = time.monotonic() + OWNER_RENEW_RETRY_SECONDS
            _LOGGER.debug("Owner API token renewal failed: %s", err)
            return False
        if renewed:
            _LOGGER.debug("Renewed the Owner API token")
        return renewed

    def _site_info(self, fresh: bool = False) -> dict[str, Any]:
        return self._run(self._site.get_site_info(force=fresh))

    # -- reads (the local client's names) --------------------------------

    def get_mode(self) -> str | None:
        return self._site_info().get("default_real_mode")

    def get_reserve(self) -> float | None:
        value = self._site_info().get("backup_reserve_percent")
        return float(value) if _number(value) else None

    def get_grid_charging(self) -> bool | None:
        info = self._site_info()
        if not info:
            return None
        return not (info.get("components") or {}).get("disallow_charge_from_grid_with_solar_installed", False)

    def get_grid_export(self) -> str | None:
        components = self._site_info().get("components") or {}
        if not components:
            return None
        # non_export_configured is not used (aiopytedapi's own read reports
        # "never" for it): it stays true on sites that do
        # export with "battery_ok"; the gateway and Tesla Fleet report the
        # rule itself.
        return components.get("customer_preferred_export_rule") or "battery_ok"

    def get_extras(self) -> dict[str, Any]:
        """Storm Watch and other cloud-only values."""
        info = self._site_info()
        if not info:
            return {}
        return site_extras(info, info.get("user_settings") or {}, info.get("components") or {}, self.get_live())

    def get_live(self) -> dict[str, Any]:
        """The site's live status (power, battery level, Wall Connectors)."""
        return self._run(self._site.get_live_status())

    def get_tariff(self) -> dict[str, Any] | None:
        """The site's tariff from the Owner API (Tesla's SITE_TARIFF), read fresh."""
        tariff = self._run(self._site.get_tariff(force=True))
        return tariff if isinstance(tariff, dict) and tariff else None

    # -- writes ----------------------------------------------------------

    def _command(self, coro: Any) -> dict[str, Any]:
        """A settings write, which raises unless Tesla accepts it."""
        result = self._run(coro)
        return result if isinstance(result, dict) and result else {"ok": True}

    def set_mode(self, mode: str) -> dict[str, Any]:
        return self._command(self._site.set_mode(mode))

    def set_reserve(self, level: int) -> dict[str, Any]:
        return self._command(self._site.set_reserve(int(level)))

    def set_grid_charging(self, enabled: bool) -> dict[str, Any]:
        return self._command(self._site.set_grid_charging(bool(enabled)))

    def set_grid_export(self, mode: str) -> dict[str, Any]:
        return self._command(self._site.set_grid_export(mode))

    def set_storm_watch(self, enabled: bool) -> dict[str, Any]:
        return self._command(self._site.set_storm_watch(bool(enabled)))

    def set_off_grid_reserve(self, percent: int) -> dict[str, Any]:
        return self._command(self._site.set_off_grid_reserve(int(percent)))

    def set_tariff(self, tou_settings: dict[str, Any]) -> dict[str, Any]:
        """Write time-of-use settings ({"tariff_content_v2": ...})."""
        return self._command(self._site.set_tariff(tou_settings))
