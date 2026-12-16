"""The route's built-in "Arrive by" time box (when no helper is picked)."""
from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity, TimeEntityDescription
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import LeaveForTrainConfigEntry
from .coordinator import parse_time
from .entity import RouteEntity

DESCRIPTION = TimeEntityDescription(key="arrive_by", name="Arrive by", icon="mdi:clock-end")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LeaveForTrainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.uses_own_time:
        async_add_entities([ArriveByTime(coordinator, DESCRIPTION)])


class ArriveByTime(RouteEntity, TimeEntity, RestoreEntity):
    """Set this to when you must be there (today, or tomorrow once it's passed)."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            restored = parse_time(last.state)
            if restored and restored != self.coordinator.own_time:
                await self.coordinator.async_set_own_time(restored)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> time | None:
        return self.coordinator.own_time

    async def async_set_value(self, value: time) -> None:
        await self.coordinator.async_set_own_time(value)
        self.async_write_ha_state()
