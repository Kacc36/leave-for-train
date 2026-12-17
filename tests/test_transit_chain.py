"""Planner tests on synthetic GTFS-RT feeds (no network). Stop IDs are made up."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from google.transit import gtfs_realtime_pb2 as rt

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components/leave_for_train"))
import transit_chain as tc  # noqa: E402

TZ = tc.TZ
NOW = datetime(2026, 12, 15, 19, 0, tzinfo=TZ)


def at(h, m, s=0, day=15):
    return datetime(2026, 12, day, h, 0, s, tzinfo=TZ) + timedelta(minutes=m)


def feed_bytes(trips, ts=NOW):
    """trips: (route, trip_id, [(stop_id, arr, dep, skipped?)], canceled?)"""
    m = rt.FeedMessage()
    m.header.gtfs_realtime_version = "2.0"
    m.header.timestamp = int(ts.timestamp())
    for i, (route, tid, stops, *rest) in enumerate(trips):
        e = m.entity.add()
        e.id = str(i)
        e.trip_update.trip.route_id = route
        e.trip_update.trip.trip_id = tid
        if rest and rest[0]:
            e.trip_update.trip.schedule_relationship = 3
        for s in stops:
            u = e.trip_update.stop_time_update.add()
            u.stop_id = s[0]
            if s[1]:
                u.arrival.time = int(s[1].timestamp())
            if s[2]:
                u.departure.time = int(s[2].timestamp())
            if len(s) > 3 and s[3]:
                u.schedule_relationship = 1
    return m.SerializeToString()


def simple(stop, t):
    return (stop, t, t)


# Test route: walk 5 -> A/C X01 -> X02 -> walk 6 -> L Y01 -> Y02 -> bus 20, buffer 20
ROUTE = tc.Route("Test", (
    tc.Fixed(5),
    tc.Ride(("A", "C"), "X01", "X02", "Home St", "Change St"),
    tc.Fixed(6, "walk"),
    tc.Ride(("L",), "Y01", "Y02", "Change Sq", "Airport"),
    tc.Fixed(20, "bus"),
), buffer_min=20)
FIRST, SECOND = tc.FEED_FOR_ROUTE_ID["A"], tc.FEED_FOR_ROUTE_ID["L"]

NW = [("A", f"n{i}", [simple("X01S", at(19, 37 + 5 * i)), simple("X02S", at(19, 44 + 5 * i))])
      for i in range(6)]
E = [("L", f"e{i}", [simple("Y01N", at(19, 40 + 6 * i)), simple("Y02N", at(20, 2 + 6 * i))])
     for i in range(8)]


def run(nw=NW, e=E, by="21:00", now=NOW, nw_ts=None, e_ts=None, route=ROUTE):
    snaps = {FIRST: tc.parse_feed_bytes(feed_bytes(nw, nw_ts or now), FIRST),
             SECOND: tc.parse_feed_bytes(feed_bytes(e, e_ts or now), SECOND)}
    return tc.plan(route, snaps, now, tc.resolve_arrive_by(by, now))


def ride_legs(c):
    return [l for l in c.legs if l.kind == "ride"]


def test_normal_chain_picks_latest_good_leave():
    # deadline 20:40 -> Airport <= 20:20 -> e3 (19:58 -> 20:20)
    # n1: X01 19:42, X02 19:49, ready 19:55 -> e3 19:58 -> 20:20 -> 20:40 OK; leave 19:37
    # n2: X01 19:47, X02 19:54, ready 20:00 -> e4 20:04 -> 20:26 -> 20:46 late
    p = run()
    assert p.status == "OK" and not p.stale
    rides = ride_legs(p.chosen)
    assert [r.trip_id for r in rides] == ["n1", "e3"]
    assert p.chosen.leave == at(19, 37) and p.chosen.arrive == at(20, 40)
    assert p.countdown_min == 37
    assert p.next_option.leave == at(19, 42) and not p.next_option.ok
    assert p.feed_age_s == {"ace": 0, "l": 0}


def test_leg_results_are_timed_end_to_end():
    c = run().chosen
    kinds = [(l.kind, l.label) for l in c.legs]
    assert kinds == [("fixed", "walk"), ("ride", "A"), ("fixed", "walk"), ("ride", "L"),
                     ("fixed", "bus")]
    assert c.legs[0].start == c.leave and c.legs[0].end == at(19, 42)
    assert c.legs[-1].end == c.arrive
    assert tc.leg_chain(c) == ("walk 5 -> A Home St 19:42 -> Change St 19:49 -> walk 6 -> "
                               "L Change Sq 19:58 -> Airport 20:20 -> bus 20")


def test_missed_connection_when_first_train_delayed():
    nw = list(NW)
    nw[1] = ("A", "n1", [simple("X01S", at(19, 42)), simple("X02S", at(19, 53))])
    p = run(nw=nw)
    assert ride_legs(p.chosen)[0].trip_id == "n0"
    bad = next(c for c in p.candidates if ride_legs(c)[0].trip_id == "n1")
    assert ride_legs(bad)[1].trip_id == "e4" and not bad.ok


def test_delay_on_later_leg_moves_arrival():
    e = list(E)
    e[3] = ("L", "e3", [simple("Y01N", at(19, 58)), simple("Y02N", at(20, 27))])
    p = run(e=e)
    assert ride_legs(p.chosen)[0].trip_id == "n0" and p.chosen.arrive == at(20, 34)


def test_late_shows_earliest_arrival():
    p = run(by="20:00")
    assert p.status == "LATE_RISK"
    assert p.chosen.arrive == min(c.arrive for c in p.candidates)
    assert "LATE RISK" in tc.format_plan(p)


def test_stale_feed_flagged():
    p = run(e_ts=NOW - timedelta(seconds=tc.STALE_AFTER_S + 1))
    assert p.stale and "STALE DATA" in tc.format_plan(p)
    assert not run(e_ts=NOW - timedelta(seconds=tc.STALE_AFTER_S)).stale


def test_no_service_is_no_chain():
    p = run(e=[])
    assert p.status == "NO_CHAIN" and "NO CHAIN" in tc.format_plan(p)


def test_missing_feed_is_no_data():
    snaps = {FIRST: tc.parse_feed_bytes(feed_bytes(NW), FIRST), SECOND: None}
    p = tc.plan(ROUTE, snaps, NOW, tc.resolve_arrive_by("21:00", NOW), ["l feed: timeout"])
    assert p.status == "NO_DATA" and p.stale and p.feed_age_s["l"] is None


def test_direction_inferred_and_wrong_direction_ignored():
    # A northbound A trip visits X02N before X01N: it goes the wrong way.
    nw = [("A", "wrong", [simple("X02N", at(19, 40)), simple("X01N", at(19, 47))])] + NW
    p = run(nw=nw)
    assert all(ride_legs(c)[0].trip_id != "wrong" for c in p.candidates)


def test_other_lines_skipped_and_cancelled():
    nw = [("E", "e-other", [simple("X01S", at(19, 45)), simple("X02S", at(19, 52))]),
          ("C", "cxl", [simple("X01S", at(19, 46)), simple("X02S", at(19, 53))], True),
          ("A", "skip", [simple("X01S", at(19, 47)), ("X02S", at(19, 54), at(19, 54), True)])]
    assert run(nw=nw).candidates == []


def test_arrival_departure_fallback():
    nw = [("C", "w1", [("X01S", at(19, 40), None), ("X02S", None, at(19, 47))])]
    e = [("L", "e1", [("Y01N", at(19, 58), None), ("Y02N", None, at(20, 20))])]
    c = run(nw=nw, e=e).chosen
    assert [(l.start, l.end) for l in ride_legs(c)] == [(at(19, 40), at(19, 47)),
                                                       (at(19, 58), at(20, 20))]


def test_countdown_crossing_zero_flips():
    p = run(now=at(19, 37, 30))      # n1's leave (19:37) has passed
    assert ride_legs(p.chosen)[0].trip_id != "n1" and p.countdown_min >= 0
    p0 = run(now=at(19, 37))
    assert ride_legs(p0.chosen)[0].trip_id == "n1" and p0.countdown_min == 0


def test_countdown_floors():
    assert run(now=at(19, 0, 59)).countdown_min == 36


def test_arrive_by_after_midnight():
    assert tc.resolve_arrive_by("01:30", at(23, 0)) == at(1, 30, day=16)
    assert tc.resolve_arrive_by("18:00", at(23, 0)) == at(18, 0)


def test_single_ride_route_and_express_variant():
    route = tc.Route("One", (tc.Ride(("6",), "Z01", "Z02"),), buffer_min=0)
    url = tc.FEED_FOR_ROUTE_ID["6"]
    f = feed_bytes([("6X", "x", [simple("Z01N", at(19, 10)), simple("Z02N", at(19, 20))])])
    p = tc.plan(route, {url: tc.parse_feed_bytes(f, url)}, NOW, at(19, 30))
    assert p.status == "OK" and p.chosen.leave == at(19, 10)
    assert route.feeds == (url,)


def test_feed_mapping():
    assert tc.feeds_for(["A", "C"]) == (FIRST,)
    assert set(tc.feeds_for(["E", "F"])) == {FIRST, tc.FEED_FOR_ROUTE_ID["F"]}
    assert tc.FEED_FOR_ROUTE_ID["FS"].endswith("bdfm")
    assert tc.route_ids_for(["S"]) == ("GS", "FS", "H")
    assert "%2F" in FIRST
    with pytest.raises(ValueError):
        tc.feeds_for(["X"])


def test_route_validation():
    with pytest.raises(ValueError):
        tc.Route("none", (tc.Fixed(5),))
    with pytest.raises(ValueError):
        tc.Ride(("A",), "A41", "A41")


def test_plan_to_dict_is_json():
    import json
    d = tc.plan_to_dict(run())
    json.dumps(d)
    assert d["chosen"]["legs"][1]["label"] == "A" and d["status"] == "OK"


# --- estimate: target past the live horizon ---------------------------------

def test_far_target_is_an_estimate():
    # Latest live chain: leave 19:57, done 20:58 (61 min).
    # Arrive by 23:00, buffer 20 -> target 22:40: 102 min past the live data.
    p = run(by="23:00")
    assert p.status == "ESTIMATE"
    assert p.chosen.arrive == at(22, 40) and p.chosen.leave == at(21, 39)
    assert p.chosen.arrive - p.chosen.leave == at(20, 58) - at(19, 57)   # same trip length
    assert p.next_option is None and all(l.trip_id == "" for l in p.chosen.legs)
    assert p.live_from == at(20, 42)    # live data reaches 57 min ahead now
    assert p.countdown_min == 159
    out = tc.format_plan(p)
    assert "LEAVE ~21:39" in out and "ESTIMATE" in out
    d = tc.plan_to_dict(p)
    assert d["estimate"] and d["live_from"] == p.live_from.isoformat()


def test_near_target_stays_live():
    p = run()          # 21:00: a live option is late, so the horizon covers the target
    assert p.status == "OK" and p.live_from is None


def test_small_gap_stays_live():
    # Latest live arrival within ESTIMATE_GAP_MIN of the target: show the live one.
    p = run(by="21:25")   # target 21:05; latest live L arrival + bus 20 = 21:04... within 15
    assert p.status in ("OK", "LATE_RISK") and p.live_from is None
