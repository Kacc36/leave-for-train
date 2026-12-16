"""Station lookup and route-config parsing, against the bundled MTA station list."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components/leave_for_train"))
import routes as rc  # noqa: E402
import stations as st  # noqa: E402
import transit_chain as tc  # noqa: E402


def test_station_list_loaded():
    assert len(st.all_stations()) > 400
    assert st.by_id("A41").name == "Jay St-MetroTech"


def test_find_by_name_prefers_line():
    assert st.find("Jay St-MetroTech", ["A"]).stop_id == "A41"
    assert st.find("Jay St-MetroTech", ["R"]).stop_id == "R29"
    assert st.find("jay st metrotech", ["C"]).stop_id == "A41"   # loose spelling


def test_find_ambiguous_lists_options():
    with pytest.raises(st.StationLookupError) as e:
        st.find("14 St-Union Sq")
    assert "A41" not in str(e.value) and "L03" in str(e.value) and "635" in str(e.value)


def test_find_typo_suggests():
    with pytest.raises(st.StationLookupError) as e:
        st.find("Howerd Beach JFK Airport", ["A"])
    assert "H03" in str(e.value)


def test_every_listed_line_has_a_feed():
    lines = {l for s in st.all_stations() for l in s.lines}
    assert lines <= set(tc.LINES)
    for line in tc.LINES:
        assert tc.feeds_for([line])


def test_example_routes_parse():
    data = json.loads((ROOT / "routes.example.json").read_text())["routes"]
    for key, r in data.items():
        route = rc.route_from_dict(r, key)
        assert route.feeds
    jfk = rc.route_from_dict(data["jfk"])
    ride = jfk.legs[1]
    assert (ride.board, ride.alight) == ("A41", "H03")
    assert jfk.buffer_min == 15 and jfk.legs[2].label == "AirTrain"


@pytest.mark.parametrize("leg, msg", [
    ({"ride": ["X"], "from": "Jay St-MetroTech", "to": "Howard Beach-JFK Airport"}, "unknown line"),
    ({"ride": ["A"], "from": "Jay St-MetroTech"}, "needs 'from' and 'to'"),
    ({"ride": ["A"], "from": "Nowhere", "to": "Howard Beach-JFK Airport"}, "no single station"),
    ({"ride": ["A"], "from": "A41", "to": "A41"}, "same station"),
    ({"walk": "five"}, "must be a number"),
    ({"walk": 999}, "0-240"),
    ({"teleport": 1}, "needs one of"),
])
def test_bad_legs_explain_themselves(leg, msg):
    with pytest.raises(rc.RouteConfigError, match=msg):
        rc.leg_from_dict(leg)


def test_route_needs_a_ride():
    with pytest.raises(rc.RouteConfigError, match="at least one subway or bus ride"):
        rc.route_from_dict({"name": "x", "legs": [{"walk": 5}]})


def test_ride_lines_accept_string():
    leg = rc.leg_from_dict({"ride": "4/5", "from": "14 St-Union Sq", "to": "Grand Central-42 St"})
    assert leg.lines == ("4", "5") and leg.board == "635"


def test_describe_leg():
    assert rc.describe_leg({"walk": 6}) == "Walk 6 min"
    assert rc.describe_leg({"fixed": 20, "label": "AirTrain"}) == "AirTrain 20 min"
    assert rc.describe_leg({"ride": ["A"], "from": "A41", "to": "H03"}) == \
        "A train Jay St-MetroTech -> Howard Beach-JFK Airport"


def test_cli_list_and_search(capsys):
    sys.path.insert(0, str(ROOT))
    import leave
    assert leave.main(["--config", str(ROOT / "routes.example.json"), "--list"]) == 0
    assert leave.main(["--stations", "howard"]) == 0
    out = capsys.readouterr().out
    assert "jfk: JFK" in out and "H03" in out
    with pytest.raises(SystemExit):
        leave.main(["--config", str(ROOT / "routes.example.json"), "--route", "jfk", "--by", "9am"])


# --- typed routes and rides from station names ---------------------------

def test_ride_lines_worked_out_from_stations():
    assert rc.resolve_ride("Jay St-MetroTech", "Howard Beach") == \
        {"ride": ["A"], "from": "A41", "to": "H03"}
    assert rc.resolve_ride("Bedford Av", "14 St-Union Sq")["ride"] == ["L"]


def test_ride_needs_lines_when_several_trains_fit():
    with pytest.raises(rc.RouteConfigError, match="pick the line"):
        rc.resolve_ride("Times Sq-42 St", "Grand Central-42 St")
    assert rc.resolve_ride("Times Sq-42 St", "Grand Central-42 St", ["7"])["ride"] == ["7"]


def test_ride_with_no_common_line():
    with pytest.raises(rc.RouteConfigError, match="no single line"):
        rc.resolve_ride("Bedford Av", "Howard Beach")


def test_parse_route_text_round_trip():
    text = "walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 20"
    legs = rc.parse_route_text(text)
    assert legs == [{"walk": 6}, {"ride": ["A"], "from": "A41", "to": "H03"},
                    {"fixed": 20, "label": "AirTrain"}]
    assert rc.route_to_text(legs) == text
    assert rc.parse_route_text(rc.route_to_text(legs)) == legs


def test_parse_route_text_forms():
    legs = rc.parse_route_text("walk 4 min\nL Bedford Av -> 14 St-Union Sq\ntransfer 3.5\n"
                               "7 Av > Jay St-MetroTech")
    assert legs[0] == {"walk": 4}
    assert legs[1]["ride"] == ["L"]
    assert legs[2] == {"fixed": 3.5, "label": "transfer"}
    assert legs[3]["from"] == "F24"        # "7 Av" is a station here, not the 7 train


@pytest.mark.parametrize("text, match", [
    ("", "at least one"),
    ("hello", "expected"),
    ("walk 999", "0-240"),
    ("Nowhere St > Bedford Av", "Nowhere"),
])
def test_parse_route_text_errors(text, match):
    with pytest.raises(rc.RouteConfigError, match=match):
        rc.parse_route_text(text)
