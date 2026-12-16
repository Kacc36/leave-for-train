"""The integration inside a real (test) Home Assistant: setup screens + sensors."""
from datetime import datetime, timedelta

import pytest
from google.transit import gtfs_realtime_pb2 as rt
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component

from custom_components.leave_for_train import transit_chain as tc
from custom_components.leave_for_train.const import DOMAIN

TZ = tc.TZ
NOW = datetime(2026, 12, 15, 19, 0, 0, tzinfo=TZ)
ACE = tc.FEED_FOR_ROUTE_ID["A"]

# Example route: walk 6 -> A Jay St-MetroTech (A41) -> Howard Beach (H03) -> AirTrain 20
ROUTE_DATA = {
    "name": "JFK",
    "arrive_by_entity": "input_datetime.arrive_by",
    "active_entity": "input_boolean.board_on",
    "buffer_min": 15,
    "legs": [{"walk": 6}, {"ride": ["A"], "from": "A41", "to": "H03"},
             {"fixed": 20, "label": "AirTrain"}],
}


def at(h, m):
    return datetime(2026, 12, 15, h, 0, tzinfo=TZ) + timedelta(minutes=m)


def feed(trips, ts=NOW):
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.header.timestamp = int(ts.timestamp())
    for i, (route, tid, stops) in enumerate(trips):
        e = msg.entity.add()
        e.id = str(i)
        e.trip_update.trip.route_id = route
        e.trip_update.trip.trip_id = tid
        for stop, t in stops:
            u = e.trip_update.stop_time_update.add()
            u.stop_id = stop
            u.arrival.time = u.departure.time = int(t.timestamp())
    return msg.SerializeToString()


# A trains every 10 min from 19:20; 30 min to Howard Beach.
# arrive_by 21:00, buffer 15 -> target 20:45 -> Howard Beach <= 20:25 -> A41 <= 19:55
ACE_BYTES = feed([("A", f"a{i}", [("A41S", at(19, 20 + 10 * i)), ("H03S", at(19, 50 + 10 * i))])
                  for i in range(6)])


@pytest.fixture
async def helpers(hass):
    await async_setup_component(hass, "input_datetime", {"input_datetime": {
        "arrive_by": {"name": "Arrive by", "has_date": False, "has_time": True,
                      "initial": "21:00"}}})
    await async_setup_component(hass, "input_boolean", {"input_boolean": {
        "board_on": {"name": "Board on", "initial": True}}})
    await hass.async_block_till_done()


@pytest.fixture
def feeds(aioclient_mock):
    aioclient_mock.get(ACE, content=ACE_BYTES)
    return aioclient_mock


async def advance(hass, freezer, to):
    """Move the frozen clock, then fire HA's (background) timers."""
    freezer.move_to(to)
    async_fire_time_changed(hass, to + timedelta(seconds=60))
    await hass.async_block_till_done(wait_background_tasks=True)


async def setup_entry(hass, data=ROUTE_DATA, options=None):
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=options or {},
                            title=data["name"], unique_id="jfk")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def state(hass, eid):
    return hass.states.get(eid)


async def test_sensors(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    assert state(hass, "sensor.leave_jfk_status").state == "ok"
    # a3 departs 19:50 -> leave 19:44, Howard Beach 20:20, AirTrain -> 20:40
    assert datetime.fromisoformat(state(hass, "sensor.leave_jfk_time").state) == at(19, 44)
    assert state(hass, "sensor.leave_jfk_countdown").state == "44"
    assert datetime.fromisoformat(state(hass, "sensor.leave_jfk_arrival").state) == at(20, 40)
    assert datetime.fromisoformat(state(hass, "sensor.leave_jfk_next_option").state) == at(19, 54)
    assert state(hass, "binary_sensor.leave_jfk_stale").state == "off"
    assert state(hass, "binary_sensor.leave_jfk_late_risk").state == "off"
    attrs = state(hass, "sensor.leave_jfk_status").attributes
    assert attrs["first_train"] == "A" and attrs["first_train_from"] == "Jay St-MetroTech"
    assert attrs["leg_chain"] == ("walk 6 -> A Jay St-MetroTech 19:50 -> "
                                  "Howard Beach-JFK Airport 20:20 -> AirTrain 20")
    assert [l["kind"] for l in attrs["legs"]] == ["fixed", "ride", "fixed"]
    assert attrs["feed_age_s"] == {"ace": 0}
    assert all("%2F" in str(c[1]) for c in feeds.mock_calls)


async def test_minute_tick(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    calls = feeds.call_count
    await advance(hass, freezer, NOW + timedelta(minutes=1))
    assert feeds.call_count == calls + 1
    assert state(hass, "sensor.leave_jfk_countdown").state == "43"


async def test_arrive_by_change_refreshes(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    await hass.services.async_call("input_datetime", "set_datetime",
                                   {"entity_id": "input_datetime.arrive_by", "time": "20:00:00"},
                                   blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "sensor.leave_jfk_status").state == "late_risk"
    assert state(hass, "binary_sensor.leave_jfk_late_risk").state == "on"


async def test_switch_off_fetches_nothing(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await hass.services.async_call("input_boolean", "turn_off",
                                   {"entity_id": "input_boolean.board_on"}, blocking=True)
    await setup_entry(hass)
    assert feeds.call_count == 0
    assert state(hass, "sensor.leave_jfk_status").state == "idle"
    assert state(hass, "sensor.leave_jfk_time").state == "unknown"
    await hass.services.async_call("input_boolean", "turn_on",
                                   {"entity_id": "input_boolean.board_on"}, blocking=True)
    await hass.async_block_till_done()
    assert feeds.call_count == 1 and state(hass, "sensor.leave_jfk_status").state == "ok"


async def test_feed_error_and_stale(hass, helpers, aioclient_mock, freezer):
    freezer.move_to(NOW)
    aioclient_mock.get(ACE, status=503)
    await setup_entry(hass)
    assert state(hass, "sensor.leave_jfk_status").state == "no_data"
    assert state(hass, "binary_sensor.leave_jfk_stale").state == "on"
    assert state(hass, "sensor.leave_jfk_time").state == "unknown"
    assert state(hass, "sensor.leave_jfk_status").attributes["errors"]


async def test_old_feed_is_stale(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    await advance(hass, freezer, NOW + timedelta(minutes=3))  # feed still stamped 19:00
    assert state(hass, "binary_sensor.leave_jfk_stale").state == "on"


async def test_unload_stops_polling(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    calls = feeds.call_count
    await advance(hass, freezer, NOW + timedelta(minutes=5))
    assert feeds.call_count == calls


async def test_build_route_in_setup_screens(hass, helpers):
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
    bad = await flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_entity": "input_datetime.nope", "buffer_min": 15})
    assert bad["errors"] == {"arrive_by_entity": "entity_not_found"}
    r = await flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_entity": "input_datetime.arrive_by",
        "active_entity": "input_boolean.board_on", "buffer_min": 15})
    assert r["type"] is FlowResultType.MENU
    assert "finish" not in r["menu_options"]          # no ride yet

    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_walk"})
    r = await flow.async_configure(r["flow_id"], {"minutes": 6, "label": "walk"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_ride"})
    r = await flow.async_configure(r["flow_id"], {"lines": ["A"]})
    assert r["step_id"] == "ride_stations"
    opts = {o["value"]: o["label"] for o in
            r["data_schema"].schema["from"].config["options"]}
    assert "A41" in opts and "R29" not in opts        # only A stations listed
    assert opts["H03"] == "Howard Beach-JFK Airport (A) - Queens"
    same = await flow.async_configure(r["flow_id"], {"from": "A41", "to": "A41"})
    assert same["errors"] == {"to": "same_station"}
    r = await flow.async_configure(r["flow_id"], {"from": "A41", "to": "H03"})
    assert "finish" in r["menu_options"]
    assert "2. A train Jay St-MetroTech -> Howard Beach-JFK Airport" in \
        r["description_placeholders"]["legs"]
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_fixed"})
    r = await flow.async_configure(r["flow_id"], {"label": "AirTrain", "minutes": 20})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_walk"})
    r = await flow.async_configure(r["flow_id"], {"minutes": 2})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "remove_last"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "finish"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "JFK"
    assert r["data"]["legs"] == ROUTE_DATA["legs"]

    again = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    dup = await flow.async_configure(again["flow_id"], {
        "name": "jfk", "arrive_by_entity": "input_datetime.arrive_by", "buffer_min": 0})
    assert dup["type"] is FlowResultType.ABORT and dup["reason"] == "already_configured"


async def test_configure_changes_minutes(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert set(k.schema if hasattr(k, "schema") else k for k in r["data_schema"].schema) >= \
        {"minutes_1", "minutes_3", "buffer_min"}
    r = await hass.config_entries.options.async_configure(r["flow_id"], {
        "arrive_by_entity": "input_datetime.arrive_by", "active_entity": "input_boolean.board_on",
        "buffer_min": 15, "minutes_1": 10, "minutes_3": 20})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # 10-min walk: same a3 train (19:50) -> leave 19:40
    assert datetime.fromisoformat(state(hass, "sensor.leave_jfk_time").state) == at(19, 40)
    assert "walk 10 ->" in state(hass, "sensor.leave_jfk_status").attributes["leg_chain"]


async def test_reconfigure_rebuilds_steps(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass, options={"minutes_1": 9})
    r = await entry.start_reconfigure_flow(hass)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_entity": "input_datetime.arrive_by",
        "active_entity": "input_boolean.board_on", "buffer_min": 10})
    assert "1. Walk 9 min" in r["description_placeholders"]["legs"]
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "remove_last"})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "add_fixed"})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"label": "AirTrain", "minutes": 15})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "finish"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.data["buffer_min"] == 10 and entry.data["legs"][0] == {"walk": 9}
    assert entry.data["legs"][2] == {"fixed": 15, "label": "AirTrain"}
    assert "minutes_1" not in entry.options


async def test_old_style_entry_fails_cleanly(hass, helpers):
    from homeassistant.config_entries import ConfigEntryState
    entry = MockConfigEntry(domain=DOMAIN, title="Leave JFK",
                            data={"report_entity": "input_datetime.arrive_by"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "Delete it and add the route again" in entry.reason
