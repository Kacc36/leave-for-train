"""Shared base entity: one 'Leave <route>' service device per route."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import RouteCoordinator


class RouteEntity(CoordinatorEntity[RouteCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: RouteCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name=f"Leave {coordinator.route.name}",
            manufacturer="Leave for Train",
            model="NYC subway live chain",
            entry_type=DeviceEntryType.SERVICE,
        )
