"""Constants and config helpers for Leave for Train."""
from __future__ import annotations

from typing import Any, Mapping

DOMAIN = "leave_for_train"

CONF_NAME = "name"
CONF_ARRIVE_BY_ENTITY = "arrive_by_entity"
CONF_ACTIVE_ENTITY = "active_entity"
CONF_ARRIVE_BY_TIME = "arrive_by_time"   # starting value of the built-in time box
CONF_BUFFER = "buffer_min"
CONF_LEGS = "legs"
CONF_BUSTIME_KEY = "bustime_api_key"     # MTA Bus Time API key (only for bus rides)

STATUS_OK = "ok"
STATUS_ESTIMATE = "estimate"      # target is past the live data: leave time estimated
STATUS_LATE_RISK = "late_risk"
STATUS_NO_CHAIN = "no_chain"
STATUS_NO_DATA = "no_data"
STATUS_NO_TIME = "no_arrive_by"   # arrive-by helper missing / unknown
STATUS_IDLE = "idle"              # on/off switch is off: nothing fetched
STATUSES = [STATUS_OK, STATUS_ESTIMATE, STATUS_LATE_RISK, STATUS_NO_CHAIN, STATUS_NO_DATA,
            STATUS_NO_TIME, STATUS_IDLE]


def minutes_key(i: int) -> str:
    return f"minutes_{i + 1}"


# Keys the Configure screen saves. When options hold "legs", they replace the
# setup data wholesale (the step editor); minutes_N keys are from 0.1.0.
EDITABLE_KEYS = (CONF_ARRIVE_BY_ENTITY, CONF_ACTIVE_ENTITY, CONF_BUFFER, CONF_LEGS)


def effective_config(data: Mapping[str, Any], options: Mapping[str, Any]) -> dict[str, Any]:
    """Route config = setup data with the Configure (options) changes applied."""
    cfg = dict(data)
    if options.get(CONF_LEGS):
        for key in EDITABLE_KEYS:
            cfg[key] = options.get(key)
        if options.get(CONF_ARRIVE_BY_TIME):
            cfg[CONF_ARRIVE_BY_TIME] = options[CONF_ARRIVE_BY_TIME]
        cfg[CONF_LEGS] = [dict(l) for l in options[CONF_LEGS]]
        if options.get(CONF_BUSTIME_KEY):
            cfg[CONF_BUSTIME_KEY] = options[CONF_BUSTIME_KEY]
        return cfg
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
