"""Problem flags for one route: stale data, late risk."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LeaveForTrainConfigEntry
from .const import STATUS_LATE_RISK
from .coordinator import RouteData
from .entity import RouteEntity


@dataclass(frozen=True, kw_only=True)
class RouteBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[RouteData], bool | None]


BINARY_SENSORS = (
    # Stale = a plan exists but a feed is old or unreadable. Idle: off
    # (nothing is presented as live; the time sensors are empty).
    RouteBinaryDescription(
        key="stale", name="Stale", icon="mdi:clock-alert-outline",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: bool(d.plan and d.plan.stale),
    ),
    RouteBinaryDescription(
        key="late_risk", name="Late risk", icon="mdi:alert",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: d.status == STATUS_LATE_RISK,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LeaveForTrainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(RouteBinary(coordinator, d) for d in BINARY_SENSORS)


class RouteBinary(RouteEntity, BinarySensorEntity):
    entity_description: RouteBinaryDescription

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)
