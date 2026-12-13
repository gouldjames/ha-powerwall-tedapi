"""Backup reserve setting and the site's grid import and export limits."""
from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant, callback

from .const import SITE_LIMIT_MAX_KW
from .coordinator import TedapiConfigEntry, TedapiCoordinator
from .entity import (
    AddConfigEntryEntitiesCallback,
    TedapiCloudEntity,
    TedapiControlEntity,
    TedapiEntity,
    add_when_reported,
)

# One setting change at a time per platform.
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TedapiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.coordinator
    if coordinator.control_enabled:
        async_add_entities([BackupReserveNumber(coordinator)])
    if coordinator.cloud_enabled:
        add_when_reported(entry, coordinator, async_add_entities,
                          [("off_grid_reserve_supported", lambda: OffGridReserveNumber(coordinator))])
    if coordinator.extras.signed_supported:
        # Once the gateway first reports its site limits, like the sensors.
        added = False

        @callback
        def add_limits() -> None:
            nonlocal added
            if not added and (coordinator.data or {}).get("site_limits") is not None:
                added = True
                async_add_entities(SiteLimitNumber(coordinator, direction) for direction in ("import", "export"))

        add_limits()
        entry.async_on_unload(coordinator.async_add_listener(add_limits))


class BackupReserveNumber(TedapiControlEntity, NumberEntity):
    """Backup reserve, on the Tesla app's scale."""

    _attr_translation_key = "backup_reserve"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "backup_reserve")

    @property
    def native_value(self) -> float | None:
        return self.data.get("reserve")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_reserve(value)


class OffGridReserveNumber(TedapiCloudEntity, NumberEntity):
    """Battery kept for the house when charging a vehicle during an outage.
    Only on sites that support it; a Tesla cloud setting."""

    _attr_translation_key = "off_grid_reserve"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: TedapiCoordinator) -> None:
        super().__init__(coordinator, "off_grid_reserve", "off_grid_reserve")

    @property
    def native_value(self) -> float | None:
        return self.extras.get("off_grid_reserve")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_off_grid_reserve(value)


class SiteLimitNumber(TedapiEntity, NumberEntity):
    """The site's grid import or export limit, in kW (signed connection).

    Disabled by default: a value typed here is sent without the confirmation
    the set_site_limit action asks for, so enabling the entity is the
    confirmation. Unknown while no limit is set; removing a limit stays with
    the action."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_device_class = NumberDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_native_min_value = 0
    _attr_native_max_value = SITE_LIMIT_MAX_KW
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: TedapiCoordinator, direction: str) -> None:
        super().__init__(coordinator, f"site_{direction}_limit")
        self._attr_translation_key = f"site_{direction}_limit"
        self._direction = direction

    @property
    def available(self) -> bool:
        # The command needs the gateway, as the buttons do.
        return super().available and bool(self.data.get("local_ok")) and self.data.get("site_limits") is not None

    @property
    def native_value(self) -> float | None:
        return (self.data.get("site_limits") or {}).get(f"{self._direction}_limit_kw")

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_site_limit(self._direction, value)
