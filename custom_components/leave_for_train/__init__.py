"""Leave for Train: when to leave, from live NYC subway trip chains."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError

from . import routes as rc
from . import stations as st
from .const import CONF_LEGS
from .coordinator import RouteCoordinator

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.TIME]

type LeaveForTrainConfigEntry = ConfigEntry[RouteCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: LeaveForTrainConfigEntry) -> bool:
    await hass.async_add_executor_job(st.all_stations)  # read the CSV off the event loop
    if not entry.data.get(CONF_LEGS):
        raise ConfigEntryError(
            "This entry has no route steps (made by an older version). "
            "Delete it and add the route again.")
    try:
        coordinator = RouteCoordinator(hass, entry)
    except rc.RouteConfigError as err:
        raise ConfigEntryError(f"Route is invalid: {err}") from err
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    coordinator.async_start()
    entry.async_on_unload(entry.add_update_listener(_reload_on_change))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _reload_on_change(hass: HomeAssistant, entry: LeaveForTrainConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: LeaveForTrainConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
