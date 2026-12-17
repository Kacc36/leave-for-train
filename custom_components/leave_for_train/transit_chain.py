"""Leave-time planner: chain live NYC subway trips along a route you define.

A route is an ordered list of legs:

    Fixed(minutes)              a walk, a transfer, an AirTrain allowance...
    Ride(lines, board, alight)  a subway ride, timed from live MTA data
    BusRide(line, board, alight) a bus ride, timed from live MTA Bus Time data
                                (needs a free Bus Time API key)

Every ride uses the *same trip's* live GTFS-Realtime times at the
boarding and alighting stations: no average ride times. For each live trip
of the first ride, the planner walks the rest of the route (catching the first
trip of each later ride that leaves after you get there) and gets an arrival.
It then shows the latest leave time that still arrives by
`arrive_by - buffer`, or, if none does, the earliest arrival flagged late.

Direction is inferred: only trips that stop at `board` before `alight` count.

Bus rides come from the Bus Time SIRI VehicleMonitoring API: every bus on the
line with its predicted arrival at each stop ahead. The API key is never part
of a feed key, error or log line: feeds are keyed "bustime:<line ref>" and the
key is only added to the request itself.

Pure Python + gtfs-realtime-bindings. No Home Assistant imports here, so the
same file runs the CLI (`leave.py`) and the HA integration.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")

STALE_AFTER_S = 120          # a feed older than this is "stale"
# Live data only covers trains/buses already running. When every live option
# gets you there more than this early, the real answer is past the live
# horizon: show an estimate (the current trip length, counted back from the
# target) until live data reaches the target.
ESTIMATE_GAP_MIN = 15
HTTP_TIMEOUT_S = 20
ARRIVE_BY_ROLLOVER_H = 6     # "HH:MM" more than 6 h in the past means tomorrow

# --------------------------------------------------------------------------
# MTA feeds (no API key). The %2F must stay encoded: "/" returns 403.
# Line -> GTFS-RT route_ids, verified against the live feeds 2026-12-15.
# --------------------------------------------------------------------------
_FEED_BASE = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs"
_FEED_LINES = {
    "": ["1", "2", "3", "4", "5", "6", "6X", "7", "7X", "GS"],
    "-ace": ["A", "C", "E", "H"],
    "-bdfm": ["B", "D", "F", "FX", "FS", "M"],
    "-g": ["G"],
    "-jz": ["J", "Z"],
    "-nqrw": ["N", "Q", "R", "W"],
    "-l": ["L"],
    "-si": ["SI", "SS"],
}
FEED_FOR_ROUTE_ID: Dict[str, str] = {
    rid: _FEED_BASE + suffix for suffix, rids in _FEED_LINES.items() for rid in rids
}
# Lines as riders (and the station list) name them -> route_ids in the feeds.
LINE_ROUTE_IDS: Dict[str, Tuple[str, ...]] = {
    "6": ("6", "6X"), "7": ("7", "7X"), "F": ("F", "FX"),
    "S": ("GS", "FS", "H"), "SIR": ("SI", "SS"),
}
LINES: Tuple[str, ...] = (
    "1", "2", "3", "4", "5", "6", "7", "A", "B", "C", "D", "E", "F", "G",
    "J", "L", "M", "N", "Q", "R", "S", "W", "Z", "SIR",
)


def route_ids_for(lines: Iterable[str]) -> Tuple[str, ...]:
    out: List[str] = []
    for line in lines:
        for rid in LINE_ROUTE_IDS.get(line, (line,)):
            if rid not in out:
                out.append(rid)
    return tuple(out)


def feeds_for(lines: Iterable[str]) -> Tuple[str, ...]:
    urls: List[str] = []
    for rid in route_ids_for(lines):
        url = FEED_FOR_ROUTE_ID.get(rid)
        if url is None:
            raise ValueError(f"unknown subway line {rid!r}")
        if url not in urls:
            urls.append(url)
    return tuple(urls)


# --------------------------------------------------------------------------
# Route definition
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Fixed:
    """Constant time: a walk, a transfer, an AirTrain allowance."""
    minutes: float
    label: str = "walk"


@dataclass(frozen=True)
class Ride:
    """A subway ride between two stations (GTFS stop IDs without N/S)."""
    lines: Tuple[str, ...]
    board: str
    alight: str
    board_name: str = ""
    alight_name: str = ""

    def __post_init__(self):
        object.__setattr__(self, "lines", tuple(self.lines))
        if not self.lines:
            raise ValueError("a ride needs at least one line")
        if self.board == self.alight:
            raise ValueError("a ride needs two different stations")


@dataclass(frozen=True)
class BusRide:
    """A bus ride between two Bus Time stops (e.g. MTA_308214).

    Bus stop IDs are one per direction, so the pair fixes the direction.
    """
    line: str                 # Bus Time line ref, e.g. "MTA NYCT_M60+"
    board: str
    alight: str
    board_name: str = ""
    alight_name: str = ""
    line_name: str = ""       # what riders call it, e.g. "M60-SBS"

    def __post_init__(self):
        if not self.line:
            raise ValueError("a bus ride needs a line")
        if self.board == self.alight:
            raise ValueError("a ride needs two different stops")

    @property
    def label(self) -> str:
        return self.line_name or short_bus_name(self.line)


Leg = Union[Fixed, Ride, BusRide]
RIDES = (Ride, BusRide)

BUS_FEED_PREFIX = "bustime:"
BUSTIME_VM_URL = "https://bustime-classic.mta.info/api/siri/vehicle-monitoring.json"
BUSTIME_OBA_URL = "https://bustime-classic.mta.info/api/where/"
BUS_AGENCIES = ("MTA NYCT", "MTABC")


def short_bus_name(line_ref: str) -> str:
    """'MTA NYCT_M60+' -> 'M60+'."""
    return line_ref.split("_", 1)[-1]


def bus_feed_key(line_ref: str) -> str:
    return BUS_FEED_PREFIX + line_ref


def is_bus_feed(key: str) -> bool:
    return key.startswith(BUS_FEED_PREFIX)


def bus_line_of(key: str) -> str:
    return key[len(BUS_FEED_PREFIX):]


def bustime_params(line_ref: str, api_key: str) -> Dict[str, str]:
    """Query for one line's live buses, with every stop ahead of each bus."""
    return {"key": api_key, "version": "2", "LineRef": line_ref,
            "VehicleMonitoringDetailLevel": "calls", "MaximumNumberOfCallsOnwards": "100"}


def redact(text: str, secret: Optional[str]) -> str:
    """Remove an API key from text bound for an error message or log."""
    text = str(text)
    if secret:
        text = text.replace(secret, "***")
        from urllib.parse import quote, quote_plus
        for enc in (quote(secret, safe=""), quote_plus(secret)):
            text = text.replace(enc, "***")
    return text


class BusTimeError(RuntimeError):
    """The Bus Time API answered with an error (bad key, unknown line...)."""


@dataclass(frozen=True)
class Route:
    name: str
    legs: Tuple[Leg, ...]
    buffer_min: float = 0

    def __post_init__(self):
        object.__setattr__(self, "legs", tuple(self.legs))
        if not any(isinstance(l, RIDES) for l in self.legs):
            raise ValueError("a route needs at least one subway or bus ride")

    @property
    def feeds(self) -> Tuple[str, ...]:
        urls: List[str] = []
        for leg in self.legs:
            if isinstance(leg, Ride):
                new = feeds_for(leg.lines)
            elif isinstance(leg, BusRide):
                new = (bus_feed_key(leg.line),)
            else:
                continue
            for u in new:
                if u not in urls:
                    urls.append(u)
        return tuple(urls)

    @property
    def needs_bus_key(self) -> bool:
        return any(isinstance(l, BusRide) for l in self.legs)


# --------------------------------------------------------------------------
# Live data model
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class StopTime:
    arrival: Optional[datetime] = None
    departure: Optional[datetime] = None

    @property
    def depart_or_arrive(self) -> Optional[datetime]:
        return self.departure or self.arrival

    @property
    def arrive_or_depart(self) -> Optional[datetime]:
        return self.arrival or self.departure


@dataclass(frozen=True)
class Trip:
    route: str
    trip_id: str
    stops: Dict[str, StopTime]       # stop_id incl. N/S suffix -> times


@dataclass(frozen=True)
class FeedSnapshot:
    url: str
    timestamp: datetime
    trips: List[Trip]


@dataclass(frozen=True)
class LegResult:
    kind: str                         # "ride" | "bus" | "fixed"
    label: str                        # line (e.g. "A", "M60-SBS") or fixed-leg label
    start: datetime
    end: datetime
    board_name: str = ""
    alight_name: str = ""
    trip_id: str = ""
    minutes: float = 0


@dataclass(frozen=True)
class Candidate:
    leave: datetime
    arrive: datetime
    legs: Tuple[LegResult, ...]
    ok: bool


@dataclass
class Plan:
    route_name: str
    now: datetime
    arrive_by: datetime
    deadline: datetime
    status: str                       # OK | ESTIMATE | LATE_RISK | NO_CHAIN | NO_DATA
    chosen: Optional[Candidate] = None
    next_option: Optional[Candidate] = None
    countdown_min: Optional[int] = None
    feed_age_s: Dict[str, Optional[int]] = field(default_factory=dict)
    stale: bool = False
    errors: List[str] = field(default_factory=list)
    candidates: List[Candidate] = field(default_factory=list)
    live_from: Optional[datetime] = None   # ESTIMATE: about when live data should take over


# --------------------------------------------------------------------------
# Feed parsing
# --------------------------------------------------------------------------
_STU_SKIPPED, _STU_NO_DATA = 1, 2   # StopTimeUpdate.ScheduleRelationship
_TRIP_CANCELED = 3                  # TripDescriptor.ScheduleRelationship


def _ts(event) -> Optional[datetime]:
    return datetime.fromtimestamp(event.time, TZ) if event.time else None


def parse_feed(feed, url: str = "") -> FeedSnapshot:
    """gtfs_realtime_pb2.FeedMessage -> FeedSnapshot (all routes in it).

    Cancelled trips and SKIPPED / NO_DATA stops are dropped, so a skipped stop
    looks like "this trip doesn't stop there".
    """
    trips: List[Trip] = []
    for ent in feed.entity:
        if not ent.HasField("trip_update"):
            continue
        tu = ent.trip_update
        if tu.trip.schedule_relationship == _TRIP_CANCELED:
            continue
        stops: Dict[str, StopTime] = {}
        for u in tu.stop_time_update:
            if u.schedule_relationship in (_STU_SKIPPED, _STU_NO_DATA):
                continue
            arr = _ts(u.arrival) if u.HasField("arrival") else None
            dep = _ts(u.departure) if u.HasField("departure") else None
            if arr or dep:
                stops[u.stop_id] = StopTime(arr, dep)
        trips.append(Trip(tu.trip.route_id, tu.trip.trip_id, stops))
    return FeedSnapshot(url, datetime.fromtimestamp(feed.header.timestamp, TZ), trips)


def parse_feed_bytes(content: bytes, url: str = "") -> FeedSnapshot:
    from google.transit import gtfs_realtime_pb2

    msg = gtfs_realtime_pb2.FeedMessage()
    msg.ParseFromString(content)
    return parse_feed(msg, url)


def _iso(v: Any) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(TZ)
    except ValueError:
        return None


def siri_error(data: Any) -> Optional[str]:
    """The error text of a SIRI response, or None if it isn't an error."""
    try:
        sd = data["Siri"]["ServiceDelivery"]
    except (KeyError, TypeError):
        return "not a Bus Time response"
    for d in sd.get("VehicleMonitoringDelivery") or []:
        ec = d.get("ErrorCondition")
        if ec:
            return str(ec.get("Description") or (ec.get("OtherError") or {}).get("ErrorText")
                       or "Bus Time error")
    return None


def parse_siri(data: Any, key: str = "") -> FeedSnapshot:
    """Bus Time SIRI VehicleMonitoring JSON (with calls) -> FeedSnapshot.

    One Trip per bus journey; its stops are the bus's current stop and every
    stop ahead with a predicted arrival. Raises BusTimeError on an API error.
    """
    err = siri_error(data)
    if err:
        raise BusTimeError(err)
    sd = data["Siri"]["ServiceDelivery"]
    ts = _iso(sd.get("ResponseTimestamp")) or datetime.now(TZ)
    trips: List[Trip] = []
    for d in sd.get("VehicleMonitoringDelivery") or []:
        for va in d.get("VehicleActivity") or []:
            j = va.get("MonitoredVehicleJourney") or {}
            calls = [j.get("MonitoredCall") or {}]
            calls += (j.get("OnwardCalls") or {}).get("OnwardCall") or []
            stops: Dict[str, StopTime] = {}
            for c in calls:
                sid = c.get("StopPointRef")
                arr, dep = _iso(c.get("ExpectedArrivalTime")), _iso(c.get("ExpectedDepartureTime"))
                if sid and (arr or dep) and sid not in stops:
                    stops[sid] = StopTime(arr, dep)
            jid = ((j.get("FramedVehicleJourneyRef") or {}).get("DatedVehicleJourneyRef")
                   or j.get("VehicleRef") or "")
            trips.append(Trip(str(j.get("LineRef") or ""), str(jid), stops))
    return FeedSnapshot(key, ts, trips)


def fetch_feed(url: str, session=None, bus_key: Optional[str] = None) -> FeedSnapshot:
    import requests

    if is_bus_feed(url):
        return fetch_bus_feed(bus_line_of(url), bus_key or "", session)
    r = (session or requests).get(url, timeout=HTTP_TIMEOUT_S)
    r.raise_for_status()
    return parse_feed_bytes(r.content, url)


def fetch_bus_feed(line_ref: str, api_key: str, session=None) -> FeedSnapshot:
    """Live buses on one line. Errors never include the key."""
    import requests

    if not api_key:
        raise BusTimeError("no Bus Time API key set")
    try:
        r = (session or requests).get(BUSTIME_VM_URL, params=bustime_params(line_ref, api_key),
                                      timeout=HTTP_TIMEOUT_S)
        try:
            data = r.json()
        except ValueError:
            r.raise_for_status()
            raise BusTimeError(f"HTTP {r.status_code}: not JSON") from None
    except BusTimeError:
        raise
    except Exception as e:  # requests errors can carry the URL, and so the key
        raise BusTimeError(redact(f"{type(e).__name__}: {e}", api_key)) from None
    return parse_siri(data, bus_feed_key(line_ref))


# --------------------------------------------------------------------------
# Planning
# --------------------------------------------------------------------------
def resolve_arrive_by(hhmm: str, now: datetime) -> datetime:
    """'HH:MM' -> aware datetime (DST-safe). Far in the past = tomorrow."""
    t = datetime.strptime(hhmm, "%H:%M").time()
    now = now.astimezone(TZ)
    when = datetime.combine(now.date(), t, tzinfo=TZ)
    if when < now - timedelta(hours=ARRIVE_BY_ROLLOVER_H):
        when = datetime.combine(now.date() + timedelta(days=1), t, tzinfo=TZ)
    return when


# (board departure, alight arrival, route_id, trip_id)
_Option = Tuple[datetime, datetime, str, str]


def ride_options(ride: Ride, trips: Iterable[Trip]) -> List[_Option]:
    """Live trips on `ride.lines` that stop at board, then later at alight."""
    rids = set(route_ids_for(ride.lines))
    out: List[_Option] = []
    for trip in trips:
        if trip.route not in rids:
            continue
        for d in ("N", "S"):
            b, a = trip.stops.get(ride.board + d), trip.stops.get(ride.alight + d)
            if not b or not a:
                continue
            dep, arr = b.depart_or_arrive, a.arrive_or_depart
            if dep and arr and arr > dep:
                out.append((dep, arr, trip.route, trip.trip_id))
    out.sort()
    return out


def bus_options(ride: BusRide, trips: Iterable[Trip]) -> List[_Option]:
    """Live buses on `ride.line` with predictions at board, then later at alight."""
    out: List[_Option] = []
    for trip in trips:
        if trip.route != ride.line:
            continue
        b, a = trip.stops.get(ride.board), trip.stops.get(ride.alight)
        if not b or not a:
            continue
        dep, arr = b.depart_or_arrive, a.arrive_or_depart
        if dep and arr and arr > dep:
            out.append((dep, arr, ride.label, trip.trip_id))
    out.sort()
    return out


def leg_options(leg: Leg, trips: Iterable[Trip]) -> List[_Option]:
    return bus_options(leg, trips) if isinstance(leg, BusRide) else ride_options(leg, trips)


def _ride_result(leg: Leg, o: _Option) -> LegResult:
    return LegResult("bus" if isinstance(leg, BusRide) else "ride", o[2], o[0], o[1],
                     leg.board_name or leg.board, leg.alight_name or leg.alight, o[3])


def build_candidates(route: Route, trips: Sequence[Trip], deadline: datetime) -> List[Candidate]:
    first = next(i for i, l in enumerate(route.legs) if isinstance(l, RIDES))
    lead_min = sum(l.minutes for l in route.legs[:first])  # all Fixed by definition
    options = {i: leg_options(l, trips) for i, l in enumerate(route.legs) if isinstance(l, RIDES)}

    out: List[Candidate] = []
    for opt in options[first]:
        dep, arr = opt[0], opt[1]
        start = dep - timedelta(minutes=lead_min)
        legs: List[LegResult] = []
        t = start
        for leg in route.legs[:first]:
            legs.append(LegResult("fixed", leg.label, t, t + timedelta(minutes=leg.minutes),
                                  minutes=leg.minutes))
            t += timedelta(minutes=leg.minutes)
        legs.append(_ride_result(route.legs[first], opt))
        t = arr
        for i in range(first + 1, len(route.legs)):
            leg = route.legs[i]
            if isinstance(leg, Fixed):
                end = t + timedelta(minutes=leg.minutes)
                legs.append(LegResult("fixed", leg.label, t, end, minutes=leg.minutes))
                t = end
                continue
            catch = next((o for o in options[i] if o[0] >= t), None)
            if catch is None:
                break
            legs.append(_ride_result(leg, catch))
            t = catch[1]
        else:
            out.append(Candidate(start, t, tuple(legs), t <= deadline))
    out.sort(key=lambda c: (c.leave, c.arrive))
    return out


def plan(route: Route, snapshots: Dict[str, Optional[FeedSnapshot]], now: datetime,
         arrive_by: datetime, errors: Sequence[str] = ()) -> Plan:
    """snapshots: feed URL -> snapshot (None if it couldn't be read)."""
    now = now.astimezone(TZ)
    deadline = arrive_by - timedelta(minutes=route.buffer_min)
    p = Plan(route.name, now, arrive_by, deadline, "NO_CHAIN", errors=list(errors))

    for url in route.feeds:
        snap = snapshots.get(url)
        age = None if snap is None else int((now - snap.timestamp).total_seconds())
        p.feed_age_s[feed_name(url)] = age
        if age is None or age > STALE_AFTER_S:
            p.stale = True
    if any(snapshots.get(u) is None for u in route.feeds):
        p.status = "NO_DATA"
        return p

    trips = [t for u in route.feeds for t in snapshots[u].trips]
    p.candidates = build_candidates(route, trips, deadline)
    viable = [c for c in p.candidates if c.leave >= now]   # passed = gone
    good = [c for c in viable if c.ok]
    if good:
        p.chosen, p.status = good[-1], "OK"
    elif viable:
        p.chosen = min(viable, key=lambda c: (c.arrive, -c.leave.timestamp()))
        p.status = "LATE_RISK"
    else:
        return p
    later = [c for c in viable if c.leave > p.chosen.leave]
    p.next_option = later[0] if later else None
    if p.status == "OK" and len(good) == len(viable):
        _maybe_estimate(p, now)
    p.countdown_min = math.floor((p.chosen.leave - now).total_seconds() / 60)
    return p


def _maybe_estimate(p: Plan, now: datetime) -> None:
    """Every live option is on time, so later ones may exist that aren't in the
    feeds yet. If even the latest arrives well before the target, show the
    latest live trip moved later to arrive at the target (an estimate)."""
    c = p.chosen
    gap = p.deadline - c.arrive
    if gap <= timedelta(minutes=ESTIMATE_GAP_MIN):
        return
    shift = timedelta(minutes=math.floor(gap.total_seconds() / 60))
    legs = tuple(LegResult(l.kind, l.label, l.start + shift, l.end + shift, l.board_name,
                           l.alight_name, "", l.minutes) for l in c.legs)
    est = Candidate(c.leave + shift, c.arrive + shift, legs, True)
    # Live data now reaches c.leave; it should reach est.leave that much earlier.
    p.live_from = est.leave - (c.leave - now)
    p.chosen, p.next_option, p.status = est, None, "ESTIMATE"


def feed_name(url: str) -> str:
    """Short name for a feed: 'ace', 'nqrw', '1-7', 'bus M60+'..."""
    if is_bus_feed(url):
        return "bus " + short_bus_name(bus_line_of(url))
    tail = url.rsplit("gtfs", 1)[-1].lstrip("-")
    return tail or "1-7"


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
def hm(dt: Optional[datetime]) -> str:
    return dt.astimezone(TZ).strftime("%H:%M") if dt else "--:--"


def _mins(m: float) -> str:
    return f"{m:g}"


def leg_chain(c: Candidate) -> str:
    parts = []
    for leg in c.legs:
        if leg.kind in ("ride", "bus"):
            parts.append(f"{leg.label} {leg.board_name} {hm(leg.start)} -> "
                         f"{leg.alight_name} {hm(leg.end)}")
        else:
            parts.append(f"{leg.label} {_mins(leg.minutes)}")
    return " -> ".join(parts)


def format_plan(p: Plan) -> str:
    ages = ", ".join(f"{k} {'?' if v is None else f'{v}s'}" for k, v in p.feed_age_s.items())
    lines = [f"{p.route_name}: arrive by {hm(p.arrive_by)} (target {hm(p.deadline)})  "
             f"now {p.now:%H:%M:%S}  feed age: {ages}"]
    if p.stale:
        lines.append(f"!! STALE DATA: a feed is missing or older than {STALE_AFTER_S}s. "
                     "Times below are NOT live.")
    lines += [f"!! {e}" for e in p.errors]
    if p.status == "NO_DATA":
        lines.append("NO DATA: could not read the MTA live data.")
        return "\n".join(lines)
    if p.chosen is None:
        lines.append("NO CHAIN: no live connection found for this route.")
        return "\n".join(lines)
    c = p.chosen
    if p.status == "ESTIMATE":
        lines.append(f"LEAVE ~{hm(c.leave)}  in {p.countdown_min} min  arrive ~{hm(c.arrive)}  "
                     f"ESTIMATE (live data reaches it ~{hm(p.live_from)})")
        lines.append(leg_chain(c))
        return "\n".join(lines)
    lines.append(f"LEAVE {hm(c.leave)}  in {p.countdown_min} min  arrive {hm(c.arrive)}  "
                 f"{'OK' if p.status == 'OK' else 'LATE RISK'}")
    lines.append(leg_chain(c))
    n = p.next_option
    lines.append(f"Next option leave {hm(n.leave)}, arrive {hm(n.arrive)}, "
                 f"{'OK' if n.ok else 'late'}" if n else "Next option: none in feed")
    return "\n".join(lines)


def candidate_to_dict(c: Optional[Candidate]) -> Optional[dict]:
    if c is None:
        return None
    return {
        "leave": c.leave.isoformat(), "arrive": c.arrive.isoformat(), "ok": c.ok,
        "legs": [{"kind": l.kind, "label": l.label, "start": l.start.isoformat(),
                  "end": l.end.isoformat(), "board": l.board_name, "alight": l.alight_name,
                  "minutes": l.minutes} for l in c.legs],
        "leg_chain": leg_chain(c),
    }


def plan_to_dict(p: Plan) -> dict:
    return {
        "route": p.route_name, "status": p.status, "now": p.now.isoformat(),
        "arrive_by": p.arrive_by.isoformat(), "deadline": p.deadline.isoformat(),
        "countdown_min": p.countdown_min, "stale": p.stale, "feed_age_s": p.feed_age_s,
        "estimate": p.status == "ESTIMATE",
        "live_from": p.live_from.isoformat() if p.live_from else None,
        "errors": p.errors, "chosen": candidate_to_dict(p.chosen),
        "next_option": candidate_to_dict(p.next_option),
    }
