"""The route's built-in "Active" switch (when no helper is picked).

Off = nothing is fetched from the MTA and the status is idle.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import LeaveForTrainConfigEntry
from .entity import RouteEntity

DESCRIPTION = SwitchEntityDescription(key="active", name="Active", icon="mdi:train-variant")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LeaveForTrainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.uses_own_switch:
        async_add_entities([ActiveSwitch(coordinator, DESCRIPTION)])


class ActiveSwitch(RouteEntity, SwitchEntity, RestoreEntity):

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state == STATE_OFF and self.coordinator.own_active:
            await self.coordinator.async_set_own_active(False)

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.own_active

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_own_active(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_own_active(False)
        self.async_write_ha_state()
