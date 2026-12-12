"""Go off-grid and reconnect.

Tesla's setIslandMode command (signed v1r) opens or closes the grid contactor,
like "Go off-grid" in the Tesla app. Each command is checked against the
gateway's grid status. An off-grid run started here reconnects at its end time,
or when the battery falls to its floor, which the Powerwall itself doesn't do.
The run is saved, so these checks go on after a restart.

A run for curtailment (2.9.0: solar on the Powerwall's own inputs is throttled
to what the house and battery take while off-grid) has a higher battery floor,
a daily limit and ends at midnight; reconnect_grid with curtailment_only ends
only such a run, so an automation never ends one it didn't start."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import time
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONTACTOR_POLL_SECONDS,
    CONTACTOR_WAIT_SECONDS,
    DISPATCH_FRESH_READ_SECONDS,
    DOMAIN,
    EVENT_OFF_GRID_ENDED,
    OFF_GRID_CHECK_SECONDS,
    OFF_GRID_CURTAIL_DAILY_MINUTES,
    OFF_GRID_CURTAIL_MIN_SOC,
    OFF_GRID_STALE_POLLS,
    OFF_GRID_STALE_SECONDS,
    RECONNECT_RETRY_SECONDS,
)
from .coordinator import TedapiCoordinator
from .privacy import scrub

_LOGGER = logging.getLogger(__name__)


def _midnight(now: datetime) -> datetime:
    """The next local midnight."""
    return dt_util.start_of_local_day(dt_util.as_local(now).date() + timedelta(days=1))


def _level_text(soc: Any) -> str:
    """A battery level for a message: "?" when there's no reading."""
    return str(soc) if isinstance(soc, (int, float)) and not isinstance(soc, bool) else "?"


def off_grid_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.off_grid")


@dataclass
class OffGridState:
    started: datetime
    ends: datetime | None
    min_soc: float | None
    curtailment: bool = False
    # False while the gateway hasn't shown the grid off since the command:
    # saved before it is sent, so a restart, or a request that couldn't be
    # taken back, doesn't leave the house off-grid with nothing watching it.
    confirmed: bool = True


class OffGridSession:
    """At most one off-grid run per Powerwall."""

    def __init__(self, hass: HomeAssistant, coordinator: TedapiCoordinator) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.state: OffGridState | None = None
        self.last_end_reason: str | None = None
        self._store = off_grid_store(hass, coordinator.config_entry.entry_id)
        self._unsubs: list[CALLBACK_TYPE] = []
        self._busy = False
        # Set from the go off-grid command until the run is saved, so a poll in
        # between doesn't count the switch as a grid outage.
        self.starting = False
        self._retry_at: float | None = None
        self._issue = False
        # Off-grid time for curtailment already used today: (local date, s).
        self._curtailed: tuple[str, float] | None = None

    @property
    def intentional(self) -> bool:
        """An off-grid run started here is on (or being started)."""
        return self.starting or self.state is not None

    @property
    def _issue_id(self) -> str:
        return f"off_grid_reconnect_failed_{self.coordinator.config_entry.entry_id}"

    def as_dict(self) -> dict[str, Any]:
        s = self.state
        if s is None:
            return {"off_grid_run": False, "last_end_reason": self.last_end_reason}
        return {
            "off_grid_run": True,
            "off_grid_since": s.started.isoformat(),
            "reconnect_at": s.ends.isoformat() if s.ends else None,
            "reconnect_below": s.min_soc,
            "curtailment": s.curtailment,
        }

    def curtailed_seconds(self, now: datetime) -> float:
        """Seconds off-grid for curtailment today (local time), a running run
        included."""
        today = dt_util.as_local(now).date().isoformat()
        used = self._curtailed[1] if self._curtailed and self._curtailed[0] == today else 0.0
        s = self.state
        if s is not None and s.curtailment and s.confirmed:
            since = max(s.started, dt_util.start_of_local_day(dt_util.as_local(now).date()))
            used += max(0.0, (now - since).total_seconds())
        return used

    def _soc(self) -> float | None:
        data = self.coordinator.data or {}
        if not data.get("local_ok", True):
            return None
        return data.get("battery_level")

    def _stale_limit(self) -> float:
        """How old the battery level may be for a run with a reconnect level."""
        interval = self.coordinator.update_interval
        polls = interval.total_seconds() * OFF_GRID_STALE_POLLS if interval else 0
        return max(float(OFF_GRID_STALE_SECONDS), polls)

    def _level_age(self, since: datetime | None = None) -> float | None:
        """Seconds since the gateway last gave a battery level (the coordinator
        records it only from a real local reading), counted from `since` at
        the latest, e.g. a run's start; None if there's neither."""
        read_at = self.coordinator.battery_level_at
        if since is not None and (read_at is None or since > read_at):
            read_at = since
        return None if read_at is None else (dt_util.utcnow() - read_at).total_seconds()

    def _level_fresh(self) -> bool:
        age = self._level_age()
        return age is not None and age <= self._stale_limit() and isinstance(self._soc(), (int, float))

    # ---- control ----

    async def async_go_off_grid(self, minutes: int | None, min_soc: float | None, *,
                                curtailment: bool = False, daily_limit: int | None = None) -> dict[str, Any]:
        data = self.coordinator.data or {}
        status = data.get("grid_status") if data.get("local_ok") else None
        if status != "UP":
            raise ServiceValidationError(
                "The Powerwall is not connected to the grid",
                translation_domain=DOMAIN, translation_key="off_grid_not_on_grid",
                translation_placeholders={"status": str(status)},
            )
        if min_soc is None:
            # Never run the house below the backup reserve unless asked to,
            # and don't start without that floor while the reserve isn't known.
            reserve = data.get("reserve")
            if not isinstance(reserve, (int, float)) or isinstance(reserve, bool):
                raise ServiceValidationError(
                    "The backup reserve is not known, so the run can't reconnect at it: give min_soc",
                    translation_domain=DOMAIN, translation_key="off_grid_reserve_unknown",
                )
            min_soc = float(reserve)
            if curtailment:
                min_soc = max(min_soc, float(OFF_GRID_CURTAIL_MIN_SOC))
        if (min_soc is not None and not self._level_fresh()
                and not (await self.coordinator.async_read_battery_level(DISPATCH_FRESH_READ_SECONDS)
                         and self._level_fresh())):
            # The reconnect level can't be checked on an old (or no) reading.
            raise ServiceValidationError(
                "The battery level hasn't been read recently, so the reconnect level can't be checked",
                translation_domain=DOMAIN, translation_key="off_grid_battery_level_unknown",
            )
        soc = self._soc()
        if min_soc is not None and isinstance(soc, (int, float)) and soc <= min_soc:
            raise ServiceValidationError(
                f"Battery level {soc}% is at or below {min_soc}%",
                translation_domain=DOMAIN, translation_key="off_grid_battery_low",
                translation_placeholders={"soc": str(soc), "limit": str(min_soc)},
            )
        left = None
        if curtailment:
            now = dt_util.utcnow()
            limit = (daily_limit or OFF_GRID_CURTAIL_DAILY_MINUTES) * 60
            left = min(limit - self.curtailed_seconds(now), (_midnight(now) - now).total_seconds())
            if left < 60:
                raise ServiceValidationError(
                    "The daily off-grid time for curtailment is used up",
                    translation_domain=DOMAIN, translation_key="off_grid_daily_limit",
                    translation_placeholders={"minutes": str(limit // 60)},
                )

        def run() -> OffGridState:
            now = dt_util.utcnow()
            ends = now + timedelta(minutes=minutes) if minutes else None
            if left is not None:
                ends = min(ends or now + timedelta(seconds=left), now + timedelta(seconds=left))
            return OffGridState(now, ends, min_soc, curtailment)

        pending = run()
        pending.confirmed = False
        self.starting = True
        try:
            # Saved before the command: if Home Assistant stops while the
            # contactor moves, the run is picked up after the restart.
            await self._store.async_save(self._state_to_save(pending))
            try:
                result = await self.coordinator.async_send_island(True)
            except HomeAssistantError:
                # Refused, or the answer was lost: take it back all the same.
                await self._async_take_back(pending)
                raise
            status = await self._async_wait(lambda s: s != "UP")
        finally:
            self.starting = False
        if status is None:
            await self._async_take_back(pending)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="off_grid_not_confirmed")

        self._cancel_timers()
        self.state = run()
        self._retry_at = None
        await self._async_save_state()
        self._arm()
        _LOGGER.warning("The Powerwall is off-grid (%s%s); it reconnects %s", status,
                        ", for curtailment" if curtailment else "", self._plan())
        self.coordinator.async_update_listeners()
        self.hass.async_create_task(self.coordinator.async_request_refresh())
        return {**self.as_dict(), "grid_status": status, "response": result}

    async def async_reconnect(self, reason: str = "requested", *, curtailment_only: bool = False) -> dict[str, Any]:
        """Close the contactor (also when no run is known, e.g. one started in
        the Tesla app) and wait until the Powerwall syncs back to the grid.
        With curtailment_only, only a run started here for curtailment."""
        if curtailment_only and not (self.state is not None and self.state.curtailment):
            return {"reconnected": False}
        result = await self.coordinator.async_send_island(False)
        status = await self._async_wait(lambda s: s in ("UP", "SYNCING"))
        if status is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="reconnect_not_confirmed")
        await self._async_end(reason)
        self.hass.async_create_task(self.coordinator.async_request_refresh())
        return {"grid_status": status, "response": result}

    async def async_load(self) -> None:
        """Pick up a run saved before a restart or reload."""
        stored = await self._store.async_load()
        if not stored:
            return
        used = stored.get("curtailed")
        if (isinstance(used, dict) and isinstance(used.get("date"), str)
                and isinstance(used.get("seconds"), (int, float))):
            self._curtailed = (used["date"], float(used["seconds"]))
        started = dt_util.parse_datetime(stored.get("started") or "")
        if started is None:
            if self._curtailed is None:
                await self._store.async_remove()
            return
        ends = dt_util.parse_datetime(stored["ends"]) if stored.get("ends") else None
        self.state = OffGridState(started, ends, stored.get("min_soc"), stored.get("curtailment") is True,
                                  stored.get("confirmed") is not False)
        data = self.coordinator.data or {}
        if data.get("local_ok") and data.get("grid_status") == "UP":
            if self.state.confirmed or self._past_wait(started):
                await self._async_end("reconnected_elsewhere")
                return
            # Saved as the command was sent: the contactor may still open.
        elif self._confirm():
            await self._async_save_state()
        _LOGGER.warning("An off-grid run started %s is still on; it reconnects %s", started, self._plan())
        self._arm()

    def async_shutdown(self) -> None:
        """Entry unloading: stop watching. A run stays saved and is watched again
        when the entry loads; the Powerwall stays off-grid meanwhile."""
        self._cancel_timers()
        if self.state is not None:
            _LOGGER.warning("Unloading while the Powerwall is off-grid: it stays off-grid until "
                            "the integration loads again or it is reconnected")

    # ---- internals ----

    def _plan(self) -> str:
        s = self.state
        parts = []
        if s and s.ends:
            parts.append(f"at {dt_util.as_local(s.ends).isoformat(timespec='minutes')}")
        if s and s.min_soc is not None:
            parts.append(f"when the battery falls to {s.min_soc}%")
        return " or ".join(parts) or "only when asked to"

    def _state_to_save(self, run: OffGridState | None = None) -> dict[str, Any]:
        """The run (this one, else the current one) and today's curtailment."""
        out: dict[str, Any] = {}
        if (s := run or self.state) is not None:
            out = {"started": s.started.isoformat(), "ends": s.ends.isoformat() if s.ends else None,
                   "min_soc": s.min_soc, "curtailment": s.curtailment}
            if not s.confirmed:
                out["confirmed"] = False
        if self._curtailed is not None:
            out["curtailed"] = {"date": self._curtailed[0], "seconds": round(self._curtailed[1])}
        return out

    async def _async_take_back(self, pending: OffGridState) -> None:
        """An off-grid request that wasn't confirmed: take it back, so the
        contactor doesn't open later on. If that fails too, watch the request
        like a run (it reconnects at its end time or reconnect level), until
        the grid shows it never went off."""
        try:
            await self.coordinator.async_send_island(False)
        except HomeAssistantError as err:
            _LOGGER.warning("Could not take back the off-grid request: %s; watching it in case the Powerwall "
                            "still goes off-grid", scrub(err))
            self._cancel_timers()
            self.state, self._retry_at = pending, None
            await self._async_save_state()
            self._arm()
            self.coordinator.async_update_listeners()
        else:
            await self._async_save_state()

    async def _async_save_state(self) -> None:
        if data := self._state_to_save():
            await self._store.async_save(data)
        else:
            await self._store.async_remove()

    @staticmethod
    def _past_wait(started: datetime) -> bool:
        """Longer since the command than the contactor takes to move."""
        return (dt_util.utcnow() - started).total_seconds() > CONTACTOR_WAIT_SECONDS

    def _confirm(self) -> bool:
        """An unconfirmed run: True once the gateway shows the grid off (the
        contactor opened after all); the caller saves it."""
        state = self.state
        data = self.coordinator.data or {}
        status = data.get("grid_status") if data.get("local_ok") else None
        if state is None or state.confirmed or status in (None, "UP", "SYNCING"):
            return False
        state.confirmed = True
        _LOGGER.warning("The Powerwall went off-grid (%s) after the request; it reconnects %s", status, self._plan())
        return True

    async def _async_wait(self, done: Callable[[str], bool]) -> str | None:
        """The gateway's grid status once done() accepts it, or None after
        CONTACTOR_WAIT_SECONDS."""
        deadline = time.monotonic() + CONTACTOR_WAIT_SECONDS
        while True:
            status = await self.coordinator.async_read_grid_status()
            if status is not None and done(status):
                return status
            if time.monotonic() >= deadline:
                return None
            await asyncio.sleep(CONTACTOR_POLL_SECONDS)

    def _arm(self) -> None:
        self._unsubs = [
            self.coordinator.async_add_listener(self._check),
            # Also between polls, and while they fail (no listener update).
            async_track_time_interval(self.hass, self._at_end, timedelta(seconds=OFF_GRID_CHECK_SECONDS)),
        ]
        if self.state and self.state.ends:
            self._unsubs.append(async_track_point_in_utc_time(self.hass, self._at_end, self.state.ends))

    def _cancel_timers(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []

    @callback
    def _at_end(self, _now: datetime) -> None:
        """The end time, or the periodic check."""
        self._check()

    @callback
    def _check(self) -> None:
        """After each poll, every minute and at the end time: reconnect when
        the run is over, the battery is low, or with a reconnect level, when
        the battery level hasn't been read for too long to check it; forget
        the run if the grid came back elsewhere."""
        state = self.state
        if state is None or self._busy:
            return
        now = dt_util.utcnow()
        data = self.coordinator.data or {}
        if data.get("local_ok") and data.get("grid_status") == "UP" and self._past_wait(state.started):
            self.hass.async_create_task(self._async_end("reconnected_elsewhere"))
            return
        if self._confirm():
            self.hass.async_create_task(self._async_save_state())
        soc = self._soc()
        reason = None
        if state.ends and now >= state.ends:
            reason = "completed"
        elif state.min_soc is not None and isinstance(soc, (int, float)) and soc <= state.min_soc:
            reason = "min_soc"
        elif (state.confirmed and state.min_soc is not None
              and (self._level_age(state.started) or 0.0) > self._stale_limit()):
            # Without a recent reading the reconnect level can't be checked:
            # rather than let the house drain the battery unseen, reconnect.
            reason = "no_reading"
        if reason is None:
            if self._issue or self._retry_at is not None:
                # A reconnect failed, but none is needed now (a fresh reading
                # came back, or the battery rose again): stop retrying, and
                # drop the repair, which would say the run has ended.
                self._retry_at = None
                if self._issue:
                    self._issue = False
                    ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return
        if self._retry_at is None or time.monotonic() >= self._retry_at:
            self._busy = True
            self.hass.async_create_task(self._async_auto_reconnect(reason))

    async def _async_auto_reconnect(self, reason: str) -> None:
        try:
            _LOGGER.warning("Reconnecting the Powerwall to the grid (%s)", reason)
            await self.async_reconnect(reason)
        except HomeAssistantError as err:
            self._retry_at = time.monotonic() + RECONNECT_RETRY_SECONDS
            _LOGGER.error("Automatic grid reconnect (%s) failed, trying again in %s s: %s",
                          reason, RECONNECT_RETRY_SECONDS, scrub(err))
            # Not for a request the gateway never showed taking effect.
            if not self._issue and self.state is not None and self.state.confirmed:
                self._issue = True
                ir.async_create_issue(
                    self.hass, DOMAIN, self._issue_id,
                    is_fixable=False,
                    is_persistent=False,
                    severity=ir.IssueSeverity.ERROR,
                    translation_key="off_grid_reconnect_failed",
                    translation_placeholders={"soc": _level_text(self._soc())},
                )
        finally:
            self._busy = False

    async def _async_end(self, reason: str) -> None:
        self._cancel_timers()
        self._retry_at = None
        if self._issue:
            self._issue = False
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        state = self.state
        if state is None:
            return
        if state.curtailment and state.confirmed:
            now = dt_util.utcnow()
            self._curtailed = (dt_util.as_local(now).date().isoformat(), self.curtailed_seconds(now))
        self.state = None
        await self._async_save_state()
        if not state.confirmed:
            # The grid never went off: no run to report.
            _LOGGER.info("The off-grid request didn't take effect; not watching it any more")
            self.coordinator.async_update_listeners()
            return
        self.last_end_reason = reason
        _LOGGER.warning("Off-grid run ended (%s)", reason)
        self.hass.bus.async_fire(EVENT_OFF_GRID_ENDED, {
            "config_entry_id": self.coordinator.config_entry.entry_id,
            "reason": reason,
            "battery_level": self._soc(),
            "curtailment": state.curtailment,
        })
        self.coordinator.async_update_listeners()
