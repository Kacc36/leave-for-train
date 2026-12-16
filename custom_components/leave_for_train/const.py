"""Constants and config helpers for Leave for Train."""
from __future__ import annotations

from typing import Any, Mapping

DOMAIN = "leave_for_train"

CONF_NAME = "name"
CONF_ARRIVE_BY_ENTITY = "arrive_by_entity"
CONF_ACTIVE_ENTITY = "active_entity"
CONF_BUFFER = "buffer_min"
CONF_LEGS = "legs"

STATUS_OK = "ok"
STATUS_LATE_RISK = "late_risk"
STATUS_NO_CHAIN = "no_chain"
STATUS_NO_DATA = "no_data"
STATUS_NO_TIME = "no_arrive_by"   # arrive-by helper missing / unknown
STATUS_IDLE = "idle"              # on/off switch is off: nothing fetched
STATUSES = [STATUS_OK, STATUS_LATE_RISK, STATUS_NO_CHAIN, STATUS_NO_DATA,
            STATUS_NO_TIME, STATUS_IDLE]


def minutes_key(i: int) -> str:
    return f"minutes_{i + 1}"


def effective_config(data: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
    """Route config = setup data with the Configure (options) tweaks applied."""
    cfg = dict(data)
    for key in (CONF_ARRIVE_BY_ENTITY, CONF_ACTIVE_ENTITY, CONF_BUFFER):
        if key in options:
            cfg[key] = options[key]
    legs = []
    for i, leg in enumerate(data.get(CONF_LEGS, [])):
        leg = dict(leg)
        k = minutes_key(i)
        if k in options:
            if "walk" in leg:
                leg["walk"] = options[k]
            elif "fixed" in leg:
                leg["fixed"] = options[k]
        legs.append(leg)
    cfg[CONF_LEGS] = legs
    return cfg
