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
  {"bus": "MTA NYCT_B63", "from": "MTA_308214", "to": "MTA_308220",
   "line_name": "B63", "from_name": "...", "to_name": "..."}
                                       bus ride; Bus Time line ref and stop IDs
                                       (one per direction). Needs a Bus Time
                                       API key. The *_name keys are display only.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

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
    if "bus" in d:
        line = str(d["bus"]).strip()
        if not line:
            raise RouteConfigError(f"{where}: a bus ride needs a line")
        try:
            board, alight = str(d["from"]).strip(), str(d["to"]).strip()
        except KeyError as e:
            raise RouteConfigError(f"{where}: a bus ride needs 'from' and 'to' stop IDs") from e
        if board == alight:
            raise RouteConfigError(f"{where}: 'from' and 'to' are the same stop")
        return tc.BusRide(line, board, alight, str(d.get("from_name") or board),
                          str(d.get("to_name") or alight), str(d.get("line_name") or ""))
    raise RouteConfigError(f"{where}: needs one of 'walk', 'fixed', 'ride' or 'bus': {d}")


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
    if "bus" in d:
        return f"{_bus_name(d)} bus {d.get('from_name') or d['from']} -> {d.get('to_name') or d['to']}"
    return str(d)


def _bus_name(d: Dict[str, Any]) -> str:
    return str(d.get("line_name") or tc.short_bus_name(str(d["bus"])))


# --- rides from two station names, and routes typed as one line of text --

def _candidates(text: str, lines: Sequence[str] = ()) -> List[st.Station]:
    """Every platform that `text` could mean (stop ID, exact name, or part of a name)."""
    hit = st.by_id(text.strip())
    if hit:
        return [hit]
    want = st._norm(text)
    pool = st.for_lines(lines) if lines else list(st.all_stations())
    exact = [s for s in pool if st._norm(s.name) == want]
    if exact:
        return exact
    return [s for s in pool if want and want in st._norm(s.name)]


def _clean_lines(lines: Any) -> Tuple[str, ...]:
    if not lines:
        return ()
    if isinstance(lines, str):
        lines = lines.replace("/", " ").split()
    return tuple(str(x).strip().upper() for x in lines if str(x).strip())


def resolve_ride(from_text: str, to_text: str, lines: Any = None) -> Dict[str, Any]:
    """A ride leg dict from two stations (names or stop IDs) and optional lines.

    With no lines given, uses the lines that stop at both stations, so
    "Bedford Av" -> "14 St-Union Sq" becomes an L ride.
    """
    lines = _clean_lines(lines)
    bad = [x for x in lines if x not in tc.LINES]
    if bad:
        raise RouteConfigError(f"unknown line(s) {' '.join(bad)}; choose from {' '.join(tc.LINES)}")
    if lines:
        try:
            a, b = st.find(from_text, lines), st.find(to_text, lines)
        except st.StationLookupError as e:
            raise RouteConfigError(str(e)) from e
        if a.stop_id == b.stop_id:
            raise RouteConfigError("'from' and 'to' are the same station")
        use = [x for x in lines if x in a.lines and x in b.lines] or list(lines)
        return {"ride": use, "from": a.stop_id, "to": b.stop_id}

    froms, tos = _candidates(from_text), _candidates(to_text)
    for text, found in ((from_text, froms), (to_text, tos)):
        if not found:
            try:
                st.find(text)          # raises with "did you mean" suggestions
            except st.StationLookupError as e:
                raise RouteConfigError(str(e)) from e
    pairs = []
    for a in froms:
        for b in tos:
            common = [x for x in a.lines if x in b.lines]
            if a.stop_id != b.stop_id and common:
                pairs.append((a, b, common))
    if not pairs:
        raise RouteConfigError(
            f"no single line runs from {from_text!r} to {to_text!r}: "
            "split it into two rides with a walk/transfer between")
    if len(pairs) > 1:
        choices = "; ".join(f"{'/'.join(c)} ({a.name} -> {b.name})" for a, b, c in pairs[:6])
        raise RouteConfigError(
            f"{from_text!r} -> {to_text!r} could be several trains; pick the line(s): {choices}")
    a, b, common = pairs[0]
    return {"ride": common, "from": a.stop_id, "to": b.stop_id}


_ARROW = re.compile(r"\s*(?:->|→|>)\s*")
_TIMED = re.compile(r"^(.*?)\s*(\d+(?:\.\d+)?)\s*(?:m|min|mins|minutes?)?\.?$", re.I)


def _num(v: str) -> Any:
    f = float(v)
    return int(f) if f.is_integer() else f


_BUS_TEXT = re.compile(r"^bus\s+(.+?)\s*:\s*(.+?)\s*(?:->|→|>)\s*(.+)$", re.I)


def parse_route_text(text: str, known: Sequence[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """Legs from text like
    "walk 4; L Bedford Av > 14 St-Union Sq; transfer 4; 4/5 14 St-Union Sq > Grand Central-42 St".

    Steps are separated by ';' or new lines. A ride is "[LINES] FROM > TO"
    (lines optional). Anything else is "LABEL MINUTES": "walk" is a walk,
    any other label (AirTrain, bus, wait...) is a fixed time.

    Bus rides ("bus LINE: FROM > TO") can't be looked up offline, so text
    can only keep the bus rides in `known` (the route's current legs), moved
    around or reused; new ones are added with the bus ride screen.
    """
    buses = {leg_to_text(l).lower(): dict(l) for l in known if "bus" in l}
    legs: List[Dict[str, Any]] = []
    steps = [s.strip() for s in re.split(r"[;\n]+", text or "") if s.strip()]
    if not steps:
        raise RouteConfigError("type at least one step")
    for n, step in enumerate(steps, 1):
        where = f"step {n} ({step!r})"
        if _BUS_TEXT.match(step):
            m = _BUS_TEXT.match(step)
            key = f"bus {m.group(1)}: {m.group(2)} > {m.group(3)}".lower()
            if key not in buses:
                raise RouteConfigError(
                    f"{where}: new bus rides can't be typed; add them with 'Add a bus ride' "
                    "(typed text can keep or move bus rides already in the route)")
            legs.append(dict(buses[key]))
            continue
        if _ARROW.search(step):
            parts = _ARROW.split(step)
            if len(parts) != 2 or not parts[0] or not parts[1]:
                raise RouteConfigError(f"{where}: a ride is 'LINES FROM > TO'")
            left, to_text = parts
            first, _, rest = left.partition(" ")
            maybe = _clean_lines(first)
            tries = []
            if rest and maybe and all(x in tc.LINES for x in maybe):
                tries.append((rest, maybe))
            tries.append((left, None))
            err: Optional[RouteConfigError] = None
            for from_text, lines in tries:
                try:
                    legs.append(resolve_ride(from_text, to_text, lines))
                    err = None
                    break
                except RouteConfigError as e:
                    err = err or e
            if err:
                raise RouteConfigError(f"{where}: {err}")
            continue
        m = _TIMED.match(step)
        if not m:
            raise RouteConfigError(f"{where}: expected 'LINES FROM > TO' or 'LABEL MINUTES'")
        label, minutes = m.group(1).strip(), _num(m.group(2))
        _minutes(minutes, where)
        if not label or label.lower() == "walk":
            legs.append({"walk": minutes})
        else:
            legs.append({"fixed": minutes, "label": label})
    return legs


def leg_to_text(d: Dict[str, Any]) -> str:
    if "walk" in d:
        return f"{d.get('label') or 'walk'} {d['walk']:g}"
    if "fixed" in d:
        return f"{d.get('label') or 'wait'} {d['fixed']:g}"
    if "ride" in d:
        lines = _clean_lines(d["ride"])
        names = []
        for key in ("from", "to"):
            s = st.by_id(str(d[key]))
            names.append(s.name if s else str(d[key]))
        return f"{'/'.join(lines)} {names[0]} > {names[1]}"
    if "bus" in d:
        return f"bus {_bus_name(d)}: {d.get('from_name') or d['from']} > {d.get('to_name') or d['to']}"
    return str(d)


def route_to_text(legs: List[Dict[str, Any]]) -> str:
    return "; ".join(leg_to_text(l) for l in legs)
