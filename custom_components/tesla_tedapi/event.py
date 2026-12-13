"""Alert events: one event each time the Powerwall raises or clears an alert."""
from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback

from .alerts import SEVERITY_STATUS
from .const import CONF_STATUS_EVENTS
from .coordinator import TedapiConfigEntry, TedapiCoordinator
from .entity import AddConfigEntryEntitiesCallback, TedapiEntity

# Coordinator-based: no limit on parallel updates.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TedapiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if not entry.runtime_data.coordinator.cloud_only:  # alerts come from the gateway only
        async_add_entities([AlertEvent(entry.runtime_data.coordinator)])


class AlertEvent(TedapiEntity, EventEntity):
    """Shows alert changes in the device's activity and the logbook, and lets
    automations trigger on them. Status alerts (normal operation, such as
    "Export limited") are left out unless the option says otherwise: some come
    and go every few minutes."""

    _attr_translation_key = "alert"
    _attr_event_types = ["raised", "cleared"]

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "alert_event")
        # The changes already fired: the coordinator also updates its
        # entities without a new reading (an option, a command's result),
        # and those must not fire the last reading's changes again.
        self._fired: list | None = None

    @property
    def _include_status(self) -> bool:
        # Read on every reading: the option changes without a reload.
        return bool(self.coordinator.config_entry.options.get(CONF_STATUS_EVENTS, False))

    @callback
    def _handle_coordinator_update(self) -> None:
        include_status = self._include_status
        changes = self.coordinator.alert_changes
        if changes is self._fired:
            changes = []
        self._fired = self.coordinator.alert_changes
        for change in changes:
            if change.severity == SEVERITY_STATUS and not include_status:
                continue
            self._trigger_event(change.kind, {
                "alert": change.name,
                "severity": change.severity,
                "description": change.description,
                "sources": change.sources,
            })
        # Also writes availability when there was nothing to report.
        super()._handle_coordinator_update()
