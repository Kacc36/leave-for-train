"""MTA Bus Time line and stop lists (OneBusAway API), for the setup screens.

Pure functions over the API's JSON, no Home Assistant imports. A free API key
comes from https://register.developer.obanyc.com/ . The key is only ever sent
in the request; nothing here logs or returns it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Tuple

try:
    from . import transit_chain as tc
except ImportError:  # CLI
    import transit_chain as tc  # type: ignore[no-redef]


@dataclass(frozen=True)
class BusLine:
    ref: str          # "MTA NYCT_M60+"
    name: str         # "M60-SBS"
    long_name: str    # "Upper West Side - LaGuardia Airport"

    @property
    def label(self) -> str:
        return f"{self.name} · {self.long_name}" if self.long_name else self.name


@dataclass(frozen=True)
class BusStop:
    stop_id: str      # "MTA_308214"
    name: str


@dataclass(frozen=True)
class Direction:
    name: str                    # "to LaGuardia Airport" style headsign
    stops: Tuple[BusStop, ...]   # in the order the bus serves them


def routes_url(agency: str) -> str:
    return f"{tc.BUSTIME_OBA_URL}routes-for-agency/{_q(agency)}.json"


def stops_url(line_ref: str) -> str:
    return f"{tc.BUSTIME_OBA_URL}stops-for-route/{_q(line_ref)}.json"


def stops_params(api_key: str) -> dict:
    return {"key": api_key, "includePolylines": "false", "version": "2"}


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def oba_error(data: Any) -> str | None:
    if not isinstance(data, dict):
        return "not a Bus Time response"
    code = data.get("code")
    if code not in (200, None):
        return str(data.get("text") or f"Bus Time error {code}")
    if not isinstance(data.get("data"), dict):
        return "not a Bus Time response"
    return None


def parse_routes(data: Any) -> List[BusLine]:
    err = oba_error(data)
    if err:
        raise tc.BusTimeError(err)
    out = []
    for r in data["data"].get("list") or []:
        if r.get("id"):
            out.append(BusLine(str(r["id"]), str(r.get("shortName") or tc.short_bus_name(r["id"])),
                               str(r.get("longName") or r.get("description") or "")))
    return out


_SMALL = {"Av": "Av", "St": "St", "Rd": "Rd", "Blvd": "Blvd", "Lga": "LGA", "Jfk": "JFK",
          "Sbs": "SBS", "Cuny": "CUNY", "Lirr": "LIRR", "Laguardia": "LaGuardia"}


def pretty_stop_name(name: str) -> str:
    """'FLATBUSH AV/CHURCH AV' -> 'Flatbush Av/Church Av'."""
    t = re.sub(r"[A-Za-z]+('[A-Za-z]+)?",
               lambda m: m.group(0)[0].upper() + m.group(0)[1:].lower(), name.strip())
    t = re.sub(r"\b(\d+)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), t)
    return re.sub(r"\b[A-Za-z]+\b", lambda m: _SMALL.get(m.group(0), m.group(0)), t)


def parse_stops(data: Any) -> List[Direction]:
    """stops-for-route JSON -> each direction's stops, in order."""
    err = oba_error(data)
    if err:
        raise tc.BusTimeError(err)
    d = data["data"]
    names = {s["id"]: str(s.get("name") or s["id"]) for s in (d.get("references") or {}).get("stops") or []
             if "id" in s}
    out = []
    for grouping in (d.get("entry") or {}).get("stopGroupings") or []:
        for g in grouping.get("stopGroups") or []:
            n = g.get("name")
            head = n.get("name") if isinstance(n, dict) else n
            stops = tuple(BusStop(i, pretty_stop_name(names.get(i, i))) for i in g.get("stopIds") or [])
            if stops:
                head = re.sub(r"^select bus\s+", "", str(head or ""), flags=re.I)
                out.append(Direction(pretty_stop_name(head), stops))
    return out


def bus_leg(line: BusLine, direction: Direction, board: str, alight: str) -> dict:
    """A route leg dict for a bus ride. Raises ValueError if the stops don't fit."""
    ids = [s.stop_id for s in direction.stops]
    if board not in ids or alight not in ids:
        raise ValueError("both stops must be on the same direction of the line")
    if board == alight:
        raise ValueError("'get on' and 'get off' are the same stop")
    if ids.index(board) > ids.index(alight):
        raise ValueError(f"the bus toward {direction.name} reaches the 'get off' stop first: "
                         "swap them, or pick the other direction")
    by = {s.stop_id: s.name for s in direction.stops}
    return {"bus": line.ref, "line_name": line.name, "from": board, "to": alight,
            "from_name": by[board], "to_name": by[alight]}
