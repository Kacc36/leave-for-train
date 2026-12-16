"""Build a Route from plain data (a JSON file, or a Home Assistant config entry).

    {
      "name": "JFK",
      "buffer_min": 15,
      "legs": [
        {"walk": 6},
        {"ride": ["A"], "from": "Jay St-MetroTech", "to": "Howard Beach-JFK Airport"},
        {"fixed": 20, "label": "AirTrain"}
      ]
    }

Leg types:
  {"walk": MIN}                        constant walk/transfer time
  {"fixed": MIN, "label": "AirTrain"}  any other constant time
  {"ride": [LINES], "from": X, "to": Y} subway ride; X/Y = station name or
                                       GTFS stop ID (e.g. "A41"). Direction is
                                       worked out from live data.
"""
from __future__ import annotations

from typing import Any, Dict, List

try:  # inside the HA integration package
    from . import stations as st
    from . import transit_chain as tc
except ImportError:  # CLI: this folder is on sys.path
    import stations as st  # type: ignore[no-redef]
    import transit_chain as tc  # type: ignore[no-redef]


class RouteConfigError(ValueError):
    pass


def _minutes(v: Any, where: str) -> float:
    try:
        m = float(v)
    except (TypeError, ValueError):
        raise RouteConfigError(f"{where}: minutes must be a number, got {v!r}") from None
    if not 0 <= m <= 240:
        raise RouteConfigError(f"{where}: minutes must be 0-240, got {m:g}")
    return m


def leg_from_dict(d: Dict[str, Any], where: str = "leg") -> tc.Leg:
    if "walk" in d:
        return tc.Fixed(_minutes(d["walk"], where), d.get("label", "walk"))
    if "fixed" in d:
        return tc.Fixed(_minutes(d["fixed"], where), d.get("label") or "wait")
    if "ride" in d:
        lines = d["ride"]
        if isinstance(lines, str):
            lines = lines.replace("/", " ").split()
        lines = tuple(str(x).upper() for x in lines)
        bad = [x for x in lines if x not in tc.LINES]
        if not lines or bad:
            raise RouteConfigError(f"{where}: unknown line(s) {bad or lines}; "
                                   f"choose from {' '.join(tc.LINES)}")
        try:
            board = st.find(str(d["from"]), lines)
            alight = st.find(str(d["to"]), lines)
        except KeyError as e:
            raise RouteConfigError(f"{where}: a ride needs 'from' and 'to'") from e
        except st.StationLookupError as e:
            raise RouteConfigError(f"{where}: {e}") from e
        if board.stop_id == alight.stop_id:
            raise RouteConfigError(f"{where}: 'from' and 'to' are the same station")
        return tc.Ride(lines, board.stop_id, alight.stop_id, board.name, alight.name)
    raise RouteConfigError(f"{where}: needs one of 'walk', 'fixed' or 'ride': {d}")


def route_from_dict(d: Dict[str, Any], default_name: str = "Route") -> tc.Route:
    legs_in: List[Dict[str, Any]] = d.get("legs") or []
    legs = [leg_from_dict(l, f"{d.get('name', default_name)} leg {i + 1}")
            for i, l in enumerate(legs_in)]
    try:
        return tc.Route(str(d.get("name") or default_name), tuple(legs),
                        _minutes(d.get("buffer_min", 0), "buffer_min"))
    except ValueError as e:
        raise RouteConfigError(str(e)) from e


def describe_leg(d: Dict[str, Any]) -> str:
    """One-line human description of a leg dict (for the HA setup screens)."""
    if "walk" in d:
        return f"Walk {d['walk']:g} min"
    if "fixed" in d:
        return f"{d.get('label') or 'Wait'} {d['fixed']:g} min"
    if "ride" in d:
        lines = d["ride"] if isinstance(d["ride"], (list, tuple)) else [d["ride"]]
        names = []
        for key in ("from", "to"):
            s = st.by_id(str(d[key]))
            names.append(s.name if s else str(d[key]))
        return f"{'/'.join(lines)} train {names[0]} -> {names[1]}"
    return str(d)
