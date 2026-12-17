"""Leave-time sensors for one route."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import LeaveForTrainConfigEntry
from . import transit_chain as tc
from .const import STATUSES
from .coordinator import RouteData
from .entity import RouteEntity


def _chosen(d: RouteData):
    return d.plan.chosen if d.plan else None


def _next(d: RouteData):
    return d.plan.next_option if d.plan else None


def _option_attrs(c: tc.Candidate | None) -> dict[str, Any]:
    if c is None:
        return {}
    d = tc.candidate_to_dict(c)
    first = next(l for l in c.legs if l.kind in ("ride", "bus"))
    return {
        "arrive": d["arrive"],
        "on_time": c.ok,
        "first_train": first.label,          # a bus line if the route starts with a bus
        "first_kind": first.kind,
        "first_train_from": first.board_name,
        "first_train_departs": first.start.isoformat(),
        "leg_chain": d["leg_chain"],
        "legs": d["legs"],
    }


def _status_attrs(d: RouteData) -> dict[str, Any]:
    p = d.plan
    if p is None:
        return {}
    return {
        "route": p.route_name,
        "arrive_by": p.arrive_by.isoformat(),
        "target": p.deadline.isoformat(),
        "feed_age_s": p.feed_age_s,
        "stale": p.stale,
        "errors": p.errors,
        "estimate": p.status == "ESTIMATE",
        "live_from": p.live_from.isoformat() if p.live_from else None,
        **_option_attrs(p.chosen),
    }


def _feed_age(d: RouteData) -> int | None:
    if d.plan is None:
        return None
    ages = list(d.plan.feed_age_s.values())
    return None if not ages or None in ages else max(ages)


@dataclass(frozen=True, kw_only=True)
class RouteSensorDescription(SensorEntityDescription):
    value_fn: Callable[[RouteData], Any]
    attrs_fn: Callable[[RouteData], dict[str, Any]] = lambda d: {}


SENSORS: tuple[RouteSensorDescription, ...] = (
    RouteSensorDescription(
        key="time", name="Time", icon="mdi:door-open",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: c.leave if (c := _chosen(d)) else None,
        attrs_fn=lambda d: _option_attrs(_chosen(d)),
    ),
    RouteSensorDescription(
        key="countdown", name="Countdown", icon="mdi:timer-sand",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=lambda d: d.plan.countdown_min if d.plan else None,
    ),
    RouteSensorDescription(
        key="arrival", name="Arrival", icon="mdi:map-marker-check",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: c.arrive if (c := _chosen(d)) else None,
    ),
    RouteSensorDescription(
        key="next_option", name="Next option", icon="mdi:door-open",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: n.leave if (n := _next(d)) else None,
        attrs_fn=lambda d: _option_attrs(_next(d)),
    ),
    RouteSensorDescription(
        key="status", name="Status", icon="mdi:train",
        device_class=SensorDeviceClass.ENUM, options=STATUSES,
        value_fn=lambda d: d.status,
        attrs_fn=_status_attrs,
    ),
    RouteSensorDescription(
        key="feed_age", name="Feed age", icon="mdi:clock-alert-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_feed_age,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LeaveForTrainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(RouteSensor(coordinator, desc) for desc in SENSORS)


class RouteSensor(RouteEntity, SensorEntity):
    entity_description: RouteSensorDescription

    @property
    def native_value(self):
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.entity_description.attrs_fn(self.coordinator.data)
