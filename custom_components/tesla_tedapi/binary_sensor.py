"""Grid connection, alerts, dispatch sessions, backup events and cloud states."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback

from .alerts import describe
from .cloud import shown_grid_status
from .coordinator import TedapiConfigEntry, TedapiCoordinator
from .dispatch import DispatchSession
from .entity import AddConfigEntryEntitiesCallback, TedapiCloudEntity, TedapiEntity, add_when_reported
from .off_grid import OffGridSession

# Coordinator-based: no limit on parallel updates.
PARALLEL_UPDATES = 0
# The gateway's network interfaces, as the network status names them.
INTERNET_INTERFACES = ("wifi", "ethernet", "cellular")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TedapiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    entities: list[BinarySensorEntity] = [GridConnectedSensor(coordinator, entry.runtime_data.off_grid)]
    if not coordinator.cloud_only:
        # Alerts come from the gateway only.
        entities += [AlertProblemSensor(coordinator), BatteryCalibratingSensor(coordinator)]
    dispatch = entry.runtime_data.dispatch
    if dispatch is not None:
        entities.append(DispatchActiveSensor(coordinator, dispatch))
    if coordinator.dispatch_supported:
        entities.append(BackupEventSensor(coordinator))
    async_add_entities(entities)
    known: set[str] = set()

    @callback
    def add_interfaces() -> None:
        interfaces = ((coordinator.data or {}).get("network") or {}).get("interfaces") or {}
        found = [name for name in INTERNET_INTERFACES if name in interfaces and name not in known]
        known.update(found)
        if found:
            async_add_entities(InternetSensor(coordinator, name) for name in found)

    add_interfaces()
    entry.async_on_unload(coordinator.async_add_listener(add_interfaces))
    if coordinator.cloud_enabled:
        add_when_reported(entry, coordinator, async_add_entities, [
            ("storm_watch_capable", lambda: CloudStateSensor(coordinator, "storm_watch_active", "storm_active")),
            ("grid_services_enabled",
             lambda: CloudStateSensor(coordinator, "grid_services_active", "grid_services_active")),
        ])


class GridConnectedSensor(TedapiEntity, BinarySensorEntity):
    """On while the Powerwall is connected to the grid; off while it runs off
    grid (an outage, or "Go off-grid") and while it syncs to reconnect. An
    off-grid run started here is shown in the attributes."""

    _attr_translation_key = "grid_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _unrecorded_attributes = frozenset({"last_updated"})

    def __init__(self, coordinator: TedapiCoordinator, off_grid: OffGridSession | None) -> None:
        super().__init__(coordinator, "grid_connected")
        self._off_grid = off_grid

    @property
    def _grid_status(self) -> str | None:
        return shown_grid_status(self.data)

    @property
    def available(self) -> bool:
        return super().available and self._grid_status is not None

    @property
    def is_on(self) -> bool:
        return self._grid_status == "UP"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {"grid_status": self._grid_status}
        if self.data.get("cloud_grid_status") is not None:
            attrs.update(source="cloud", last_updated=self.data.get("cloud_grid_updated"))
        if self._off_grid is not None:
            attrs.update(self._off_grid.as_dict())
        return attrs


class AlertProblemSensor(TedapiEntity, BinarySensorEntity):
    """On while a Powerwall warning or fault has lasted the problem delay
    (10 minutes unless changed in the options)."""

    _attr_translation_key = "alert_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "alert_problem")

    @property
    def is_on(self) -> bool:
        return bool(self.data.get("alert_problems"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        texts = self.coordinator.texts
        return {
            "problems": [
                {"alert": name, "description": describe(name, texts)[1], "severity": describe(name, texts)[0]}
                for name in self.data.get("alert_problems") or []
            ],
            "minutes_before_problem": int(self.coordinator.problem_after.total_seconds() // 60),
        }


class BatteryCalibratingSensor(TedapiEntity, BinarySensorEntity):
    """On while the Powerwall calibrates its charge level, or a postponed
    calibration waits (see CalibrationTracker.calibrating())."""

    _attr_translation_key = "battery_calibrating"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "battery_calibrating")

    @property
    def available(self) -> bool:
        return super().available and bool(self.data.get("local_ok"))

    @property
    def is_on(self) -> bool:
        # The tracker's: it remembers a request whose calibration has ended.
        return bool((self.data.get("calibration") or {}).get("started"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When the current calibration started, and when and how the last
        one ended (seen here; kept across restarts)."""
        return dict(self.data.get("calibration") or {})


class DispatchActiveSensor(TedapiEntity, BinarySensorEntity):
    """On while a dispatch session started by this integration runs."""

    _attr_translation_key = "dispatch_active"

    def __init__(self, coordinator: TedapiCoordinator, dispatch: DispatchSession) -> None:
        super().__init__(coordinator, "dispatch_active")
        self._dispatch = dispatch

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._dispatch.async_add_listener(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._dispatch.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs = self._dispatch.as_dict()
        attrs.pop("active", None)
        return attrs


class BackupEventSensor(TedapiEntity, BinarySensorEntity):
    """On while a backup event runs on the gateway: a max backup started
    here or in the Tesla app, or one Storm Watch scheduled. The Powerwall
    then charges to full and holds it. Read locally over signed v1r."""

    _attr_translation_key = "backup_event"

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "backup_event")

    @property
    def event(self) -> dict[str, Any] | None:
        return self.data.get("backup_event")

    @property
    def available(self) -> bool:
        return super().available and bool(self.data.get("local_ok")) and self.event is not None

    @property
    def is_on(self) -> bool | None:
        return bool(self.event["active"]) if self.event else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        event = self.event or {}
        return {
            "kind": event.get("kind"),
            "start": event["start"].isoformat() if event.get("start") else None,
            "end": event["end"].isoformat() if event.get("end") else None,
        }


class CloudStateSensor(TedapiCloudEntity, BinarySensorEntity):
    """Storm Watch or grid services active, as the Tesla cloud reports it."""

    def __init__(self, coordinator: TedapiCoordinator, key: str, value_key: str) -> None:
        super().__init__(coordinator, key, value_key)
        self._attr_translation_key = key

    @property
    def is_on(self) -> bool | None:
        value = self.extras.get(self._value_key)
        return bool(value) if value is not None else None


class InternetSensor(TedapiEntity, BinarySensorEntity):
    """On while the gateway reaches the internet over one network interface
    (the network status, read every few minutes)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TedapiCoordinator, interface: str) -> None:
        super().__init__(coordinator, f"{interface}_internet")
        self._interface = interface
        self._attr_translation_key = f"{interface}_internet"

    @property
    def _values(self) -> dict[str, Any]:
        return (((self.data.get("network") or {}).get("interfaces") or {}).get(self._interface)) or {}

    @property
    def available(self) -> bool:
        return super().available and bool(self.data.get("local_ok")) and bool(self._values)

    @property
    def is_on(self) -> bool:
        return bool(self._values.get("internet"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        values = self._values
        return {"enabled": values.get("enabled"), "connected": values.get("connected"),
                "tesla": values.get("tesla"), "state": values.get("state")}
