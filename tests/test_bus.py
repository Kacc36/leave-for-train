"""Bus rides: SIRI parsing, planning, line/stop lists, key redaction.

Everything here is synthetic: made-up line "MTA NYCT_X9+" and stops MTA_9000xx.
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components/leave_for_train"))
import bustime as bt  # noqa: E402
import routes as rc  # noqa: E402
import transit_chain as tc  # noqa: E402

TZ = tc.TZ
NOW = datetime(2026, 12, 15, 19, 0, tzinfo=TZ)
LINE = "MTA NYCT_X9+"
KEY = "test-key-0123456789abcdef"


def at(h, m):
    return datetime(2026, 12, 15, h, 0, tzinfo=TZ) + timedelta(minutes=m)


def iso(t):
    return t.isoformat(timespec="milliseconds")


def siri(buses, ts=NOW):
    """buses: (journey_id, [(stop_id, expected arrival or None)]); first call = MonitoredCall."""
    acts = []
    for jid, calls in buses:
        cs = [{"StopPointRef": s, "StopPointName": [s],
               **({"ExpectedArrivalTime": iso(t)} if t else {})} for s, t in calls]
        acts.append({"RecordedAtTime": iso(ts), "MonitoredVehicleJourney": {
            "LineRef": LINE, "DirectionRef": "0", "PublishedLineName": ["X9-SBS"],
            "FramedVehicleJourneyRef": {"DataFrameRef": "2026-12-15", "DatedVehicleJourneyRef": jid},
            "VehicleRef": "MTA NYCT_" + jid,
            "MonitoredCall": cs[0] if cs else {}, "OnwardCalls": {"OnwardCall": cs}}})
    return {"Siri": {"ServiceDelivery": {"ResponseTimestamp": iso(ts),
            "VehicleMonitoringDelivery": [{"ResponseTimestamp": iso(ts), "VehicleActivity": acts}]}}}


# Buses every 8 min reach the boarding stop from 19:10; 25 min ride.
BUSES = [(f"j{i}", [("MTA_900001", at(19, 10 + 8 * i)), ("MTA_900002", at(19, 20 + 8 * i)),
                    ("MTA_900003", at(19, 35 + 8 * i))]) for i in range(5)]
ROUTE = tc.Route("Airport", (tc.Fixed(10), tc.BusRide(LINE, "MTA_900001", "MTA_900003",
                                                      "First St", "Terminal Z", "X9-SBS")),
                 buffer_min=10)
FEED = tc.bus_feed_key(LINE)


def test_parse_siri():
    snap = tc.parse_siri(siri(BUSES), FEED)
    assert snap.timestamp == NOW and len(snap.trips) == 5
    t = snap.trips[0]
    assert t.route == LINE and t.trip_id == "j0"
    assert t.stops["MTA_900003"].arrival == at(19, 35)


def test_calls_without_prediction_are_skipped():
    snap = tc.parse_siri(siri([("j", [("MTA_900001", None), ("MTA_900003", at(19, 40))])]), FEED)
    assert "MTA_900001" not in snap.trips[0].stops


def test_siri_error_raises():
    err = {"Siri": {"ServiceDelivery": {"VehicleMonitoringDelivery": [
        {"ErrorCondition": {"OtherError": {"ErrorText": "API key is not authorized."},
                            "Description": "API key is not authorized."}}]}}}
    with pytest.raises(tc.BusTimeError, match="not authorized"):
        tc.parse_siri(err, FEED)
    with pytest.raises(tc.BusTimeError):
        tc.parse_siri({"nope": 1}, FEED)


def test_route_feeds_use_key_free_name():
    assert ROUTE.feeds == (FEED,) and ROUTE.needs_bus_key
    assert KEY not in FEED and tc.feed_name(FEED) == "bus X9+"


def test_plan_bus_route():
    # arrive 20:30, buffer 10 -> Terminal Z by 20:20. j1: board 19:18, off 19:43 ... j4: 19:42 -> 20:07
    p = tc.plan(ROUTE, {FEED: tc.parse_siri(siri(BUSES), FEED)}, NOW,
                tc.resolve_arrive_by("20:30", NOW))
    assert p.status == "OK" and not p.stale
    bus = p.chosen.legs[1]
    assert (bus.kind, bus.label, bus.board_name) == ("bus", "X9-SBS", "First St")
    assert bus.start == at(19, 42) and p.chosen.leave == at(19, 32)
    assert "X9-SBS First St 19:42 -> Terminal Z 20:07" in tc.leg_chain(p.chosen)
    assert p.countdown_min == 32


def test_wrong_direction_ignored():
    # Stops in reverse order: the bus doesn't go board -> alight.
    rev = tc.BusRide(LINE, "MTA_900003", "MTA_900001")
    assert tc.bus_options(rev, tc.parse_siri(siri(BUSES), FEED).trips) == []


def test_other_line_ignored():
    other = tc.BusRide("MTA NYCT_Q1", "MTA_900001", "MTA_900003")
    assert tc.bus_options(other, tc.parse_siri(siri(BUSES), FEED).trips) == []


def test_bus_then_subway():
    from google.transit import gtfs_realtime_pb2 as rt
    m = rt.FeedMessage()
    m.header.gtfs_realtime_version = "2.0"
    m.header.timestamp = int(NOW.timestamp())
    for i in range(6):
        e = m.entity.add()
        e.id = str(i)
        e.trip_update.trip.route_id, e.trip_update.trip.trip_id = "L", f"l{i}"
        for stop, t in (("Y01N", at(19, 30 + 5 * i)), ("Y02N", at(19, 45 + 5 * i))):
            u = e.trip_update.stop_time_update.add()
            u.stop_id, u.arrival.time = stop, int(t.timestamp())
    route = tc.Route("Mixed", (tc.BusRide(LINE, "MTA_900001", "MTA_900002"), tc.Fixed(3),
                               tc.Ride(("L",), "Y01", "Y02")))
    L = tc.FEED_FOR_ROUTE_ID["L"]
    assert route.feeds == (FEED, L)
    snaps = {FEED: tc.parse_siri(siri(BUSES), FEED), L: tc.parse_feed_bytes(m.SerializeToString(), L)}
    p = tc.plan(route, snaps, NOW, tc.resolve_arrive_by("21:00", NOW))
    c = p.candidates[0]    # j0 off 19:20, +3 = 19:23 -> l0 19:30 -> 19:45
    assert [l.kind for l in c.legs] == ["bus", "fixed", "ride"] and c.arrive == at(19, 45)


def test_missing_bus_feed_is_no_data():
    p = tc.plan(ROUTE, {FEED: None}, NOW, tc.resolve_arrive_by("20:30", NOW), ["bus X9+ feed: x"])
    assert p.status == "NO_DATA" and p.stale


def test_bus_only_route_is_valid_and_needs_a_ride():
    with pytest.raises(ValueError, match="subway or bus ride"):
        tc.Route("x", (tc.Fixed(5),))


def test_redact():
    assert tc.redact(f"GET https://x/?key={KEY}&v=2 failed", KEY) == "GET https://x/?key=***&v=2 failed"
    assert tc.redact("key=a%2Bb", "a+b") == "key=***"
    assert tc.redact("nothing", "") == "nothing"


class _BoomSession:
    def get(self, url, params=None, timeout=None):
        raise ConnectionError(f"failed for {url}?key={params['key']}")


def test_fetch_errors_never_show_key():
    with pytest.raises(tc.BusTimeError) as e:
        tc.fetch_bus_feed(LINE, KEY, _BoomSession())
    assert KEY not in str(e.value) and "***" in str(e.value)
    with pytest.raises(tc.BusTimeError, match="no Bus Time API key"):
        tc.fetch_bus_feed(LINE, "", _BoomSession())


def test_bustime_params():
    p = tc.bustime_params(LINE, KEY)
    assert p["LineRef"] == LINE and p["VehicleMonitoringDetailLevel"] == "calls"


# --- route config -------------------------------------------------------

BUS_LEG = {"bus": LINE, "line_name": "X9-SBS", "from": "MTA_900001", "to": "MTA_900003",
           "from_name": "First St", "to_name": "Terminal Z"}


def test_leg_from_dict_bus():
    leg = rc.leg_from_dict(BUS_LEG)
    assert leg == tc.BusRide(LINE, "MTA_900001", "MTA_900003", "First St", "Terminal Z", "X9-SBS")
    assert rc.describe_leg(BUS_LEG) == "X9-SBS bus First St -> Terminal Z"
    with pytest.raises(rc.RouteConfigError, match="same stop"):
        rc.leg_from_dict({**BUS_LEG, "to": "MTA_900001"})


def test_typed_route_keeps_known_bus_rides():
    text = rc.route_to_text([{"walk": 10}, BUS_LEG])
    assert text == "walk 10; bus X9-SBS: First St > Terminal Z"
    legs = rc.parse_route_text("bus X9-SBS: First St > Terminal Z; walk 5", [{"walk": 10}, BUS_LEG])
    assert legs == [BUS_LEG, {"walk": 5}]
    with pytest.raises(rc.RouteConfigError, match="Add a bus ride"):
        rc.parse_route_text("bus Q1: A > B", [BUS_LEG])
    assert rc.parse_route_text("bus 10") == [{"fixed": 10, "label": "bus"}]


# --- line and stop lists -------------------------------------------------

ROUTES_JSON = {"code": 200, "version": 2, "data": {"limitExceeded": False, "references": {}, "list": [
    {"id": LINE, "shortName": "X9-SBS", "longName": "Somewhere - Airport", "agencyId": "MTA NYCT"},
    {"id": "MTA NYCT_X10", "shortName": "X10", "longName": "", "description": "Via Main St"}]}}
STOPS_JSON = {"code": 200, "data": {
    "entry": {"routeId": LINE, "stopGroupings": [{"stopGroups": [
        {"id": "0", "name": {"name": "SELECT BUS AIRPORT TERMINAL Z", "type": "destination"},
         "stopIds": ["MTA_900001", "MTA_900002", "MTA_900003"]},
        {"id": "1", "name": {"name": "SELECT BUS DOWNTOWN"},
         "stopIds": ["MTA_900013", "MTA_900011"]}]}]},
    "references": {"stops": [
        {"id": "MTA_900001", "name": "FIRST AV SOUTH/31 ST"},
        {"id": "MTA_900002", "name": "MAIN ST/2 AV"},
        {"id": "MTA_900003", "name": "LGA/TERMINAL Z"},
        {"id": "MTA_900013", "name": "LGA/TERMINAL Z"},
        {"id": "MTA_900011", "name": "FIRST AV/31 ST"}]}}}


def test_parse_routes():
    lines = bt.parse_routes(ROUTES_JSON)
    assert lines[0] == bt.BusLine(LINE, "X9-SBS", "Somewhere - Airport")
    assert lines[1].label == "X10 · Via Main St"
    with pytest.raises(tc.BusTimeError, match="bad key"):
        bt.parse_routes({"code": 401, "text": "bad key", "data": None})


def test_parse_stops_and_bus_leg():
    dirs = bt.parse_stops(STOPS_JSON)
    assert [d.name for d in dirs] == ["Airport Terminal Z", "Downtown"]
    assert dirs[0].stops[0] == bt.BusStop("MTA_900001", "First Av South/31 St")
    assert dirs[0].stops[2].name == "LGA/Terminal Z"
    line = bt.parse_routes(ROUTES_JSON)[0]
    leg = bt.bus_leg(line, dirs[0], "MTA_900001", "MTA_900003")
    assert leg == {"bus": LINE, "line_name": "X9-SBS", "from": "MTA_900001", "to": "MTA_900003",
                   "from_name": "First Av South/31 St", "to_name": "LGA/Terminal Z"}
    with pytest.raises(ValueError, match="swap"):
        bt.bus_leg(line, dirs[0], "MTA_900003", "MTA_900001")
    with pytest.raises(ValueError, match="same direction"):
        bt.bus_leg(line, dirs[0], "MTA_900001", "MTA_900011")


def test_urls_encode_line_ref():
    assert bt.stops_url(LINE).endswith("stops-for-route/MTA%20NYCT_X9%2B.json")
    assert bt.routes_url("MTA NYCT").endswith("routes-for-agency/MTA%20NYCT.json")
