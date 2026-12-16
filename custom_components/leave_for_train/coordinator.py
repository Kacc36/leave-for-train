"""Fetch the route's MTA feeds once a minute and compute the plan."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from yarl import URL

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from . import routes as rc
from . import transit_chain as tc
from .const import (
    CONF_ACTIVE_ENTITY,
    CONF_ARRIVE_BY_ENTITY,
    DOMAIN,
    STATUS_IDLE,
    STATUS_NO_TIME,
    effective_config,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class RouteData:
    status: str                       # one of const.STATUSES
    plan: Optional[tc.Plan] = None    # None when idle / no arrive-by time


def arrive_by_from_state(state: Optional[State], now: datetime) -> Optional[datetime]:
    """Arrive-by datetime from an input_datetime helper (time-only or date+time)."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    attrs = state.attributes
    if attrs.get("has_date") and attrs.get("has_time") and "timestamp" in attrs:
        return datetime.fromtimestamp(attrs["timestamp"], tc.TZ)
    if attrs.get("has_time") and "hour" in attrs and "minute" in attrs:
        return tc.resolve_arrive_by(f"{attrs['hour']:02d}:{attrs['minute']:02d}", now)
    return None


class RouteCoordinator(DataUpdateCoordinator[RouteData]):
    """Refreshes at second 0 of every minute, and when a helper changes."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        cfg = effective_config(entry.data, entry.options)
        self.route: tc.Route = rc.route_from_dict(cfg)
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {self.route.name}",
            update_interval=None,  # driven by the minute tick below
        )
        self.arrive_by_entity: str = cfg[CONF_ARRIVE_BY_ENTITY]
        self.active_entity: Optional[str] = cfg.get(CONF_ACTIVE_ENTITY) or None
        self._session = async_get_clientsession(hass)

    @callback
    def async_start(self) -> None:
        entry = self.config_entry
        entry.async_on_unload(async_track_time_change(self.hass, self._tick, second=0))
        watched = [self.arrive_by_entity] + ([self.active_entity] if self.active_entity else [])
        entry.async_on_unload(
            async_track_state_change_event(self.hass, watched, self._helper_changed))

    async def _tick(self, _now: datetime) -> None:
        await self.async_refresh()

    async def _helper_changed(self, _event: Event) -> None:
        await self.async_refresh()

    async def _fetch(self, url: str) -> tc.FeedSnapshot:
        # encoded=True keeps the %2F intact; the plain-slash URL returns 403.
        async with asyncio.timeout(tc.HTTP_TIMEOUT_S):
            resp = await self._session.get(URL(url, encoded=True))
            resp.raise_for_status()
            content = await resp.read()
        return await self.hass.async_add_executor_job(tc.parse_feed_bytes, content, url)

    async def _async_update_data(self) -> RouteData:
        if self.active_entity:
            active = self.hass.states.get(self.active_entity)
            if active is None or active.state != STATE_ON:
                return RouteData(STATUS_IDLE)

        arrive_by = arrive_by_from_state(self.hass.states.get(self.arrive_by_entity),
                                         dt_util.now())
        if arrive_by is None:
            return RouteData(STATUS_NO_TIME)

        urls = self.route.feeds
        results = await asyncio.gather(*(self._fetch(u) for u in urls), return_exceptions=True)
        snaps: dict[str, Optional[tc.FeedSnapshot]] = {}
        errors: list[str] = []
        for url, res in zip(urls, results):
            if isinstance(res, asyncio.CancelledError):
                raise res
            if isinstance(res, BaseException):
                snaps[url] = None
                errors.append(f"{tc.feed_name(url)} feed: {type(res).__name__}: {res}")
                _LOGGER.warning("MTA %s feed failed: %s", tc.feed_name(url), res)
            else:
                snaps[url] = res

        # Never raise: an unreadable feed shows as no_data + stale, not hidden.
        plan = tc.plan(self.route, snaps, dt_util.now(), arrive_by, errors)
        return RouteData(plan.status.lower(), plan)
