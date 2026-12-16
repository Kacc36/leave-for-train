"""Subway station lookup, from MTA's public station list (stations.csv).

One row per platform group: a station complex like Jay St-MetroTech has one
row for the A/C/F and another for the R, each with its own GTFS stop ID.
No Home Assistant imports, so the CLI can use it too.
"""
from __future__ import annotations

import csv
import difflib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

CSV_PATH = Path(__file__).with_name("stations.csv")
BOROUGHS = {"M": "Manhattan", "Bk": "Brooklyn", "Q": "Queens", "Bx": "Bronx", "SI": "Staten Island"}


@dataclass(frozen=True)
class Station:
    stop_id: str
    name: str
    borough: str
    lines: Tuple[str, ...]      # daytime lines, as the MTA lists them
    line: str                   # physical line, e.g. "8th Av - Fulton St"
    north: str                  # what "northbound" means here, e.g. "Manhattan"
    south: str

    @property
    def label(self) -> str:
        boro = BOROUGHS.get(self.borough, self.borough)
        return f"{self.name} ({' '.join(self.lines)}) - {boro}"


@lru_cache(maxsize=1)
def all_stations() -> Tuple[Station, ...]:
    with CSV_PATH.open(newline="") as f:
        return tuple(
            Station(r["stop_id"], r["name"], r["borough"], tuple(r["routes"].split()),
                    r["line"], r["north"], r["south"])
            for r in csv.DictReader(f)
        )


def by_id(stop_id: str) -> Optional[Station]:
    stop_id = stop_id.upper()
    return next((s for s in all_stations() if s.stop_id == stop_id), None)


def for_lines(lines: Sequence[str]) -> List[Station]:
    """Stations where any of these lines stops (by MTA daytime service)."""
    want = set(lines)
    return [s for s in all_stations() if want & set(s.lines)]


def _norm(s: str) -> str:
    s = s.lower().replace("street", "st").replace("avenue", "av").replace("ave", "av")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class StationLookupError(ValueError):
    pass


def find(name_or_id: str, lines: Sequence[str] = ()) -> Station:
    """Resolve a station by GTFS stop ID or name, preferring ones on `lines`.

    Raises StationLookupError with suggestions if it's missing or ambiguous.
    """
    hit = by_id(name_or_id)
    if hit:
        return hit
    want = _norm(name_or_id)
    pool = for_lines(lines) if lines else list(all_stations())
    exact = [s for s in pool if _norm(s.name) == want]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise StationLookupError(
            f"{name_or_id!r} matches several platforms; use a stop ID: "
            + "; ".join(f"{s.stop_id} = {s.label}" for s in exact))
    contains = [s for s in pool if want and want in _norm(s.name)]
    if len(contains) == 1:
        return contains[0]
    names = {_norm(s.name): s for s in pool}
    close = [names[n] for n in difflib.get_close_matches(want, names, n=5, cutoff=0.6)]
    options = contains[:8] or close
    on = f" on {'/'.join(lines)}" if lines else ""
    hint = ("; did you mean: " + "; ".join(f"{s.stop_id} = {s.label}" for s in options)) if options else ""
    raise StationLookupError(f"no single station {name_or_id!r}{on}{hint}")
