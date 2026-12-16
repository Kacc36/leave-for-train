"""The integration inside a real (test) Home Assistant: setup screens + sensors."""
from datetime import datetime, timedelta

import pytest
from google.transit import gtfs_realtime_pb2 as rt
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from homeassistant import config_entries
from homeassistant.core import State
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


BUILTIN_DATA = {k: v for k, v in ROUTE_DATA.items()
                if k not in ("arrive_by_entity", "active_entity")} | {"arrive_by_time": "21:00:00"}


def leave_at(hass):
    return datetime.fromisoformat(state(hass, "sensor.leave_jfk_time").state)


async def test_build_route_in_setup_screens(hass, helpers):
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
    bad = await flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_time": "21:00:00", "buffer_min": 15,
        "own_helpers": {"arrive_by_entity": "input_datetime.nope"}})
    assert bad["errors"] == {"arrive_by_entity": "entity_not_found"}
    r = await flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_time": "21:00:00", "buffer_min": 15})
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "legs"
    assert "finish" not in r["menu_options"]          # no ride yet

    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_walk"})
    r = await flow.async_configure(r["flow_id"], {"minutes": 6, "label": "walk"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_ride"})
    assert r["step_id"] == "add_ride"
    opts = {o["value"]: o["label"] for o in r["data_schema"].schema["from"].config["options"]}
    assert len(opts) > 400 and opts["H03"] == "Howard Beach-JFK Airport (A) - Queens"
    same = await flow.async_configure(r["flow_id"], {"from": "A41", "to": "A41"})
    assert same["step_id"] == "add_ride" and same["description_placeholders"]["problem"]
    # Typed names work too, and the line (A) is worked out from the stations.
    r = await flow.async_configure(r["flow_id"], {"from": "Jay St-MetroTech", "to": "Howard Beach"})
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
    assert r["data"]["arrive_by_entity"] is None and r["data"]["arrive_by_time"] == "21:00:00"

    again = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    dup = await flow.async_configure(again["flow_id"], {
        "name": "jfk", "arrive_by_time": "09:00:00", "buffer_min": 0})
    assert dup["type"] is FlowResultType.ABORT and dup["reason"] == "already_configured"


async def test_type_route_in_setup(hass):
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await flow.async_configure(r["flow_id"], {
        "name": "JFK", "arrive_by_time": "21:00:00", "buffer_min": 15})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "type_route"})
    bad = await flow.async_configure(r["flow_id"], {"route": "walk 6; Nowhere St > Howard Beach"})
    assert bad["step_id"] == "type_route" and "Nowhere" in bad["description_placeholders"]["problem"]
    r = await flow.async_configure(r["flow_id"], {
        "route": "walk 6\nA Jay St-MetroTech > Howard Beach-JFK Airport\nAirTrain 20"})
    assert r["step_id"] == "legs"
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "finish"})
    assert r["data"]["legs"] == ROUTE_DATA["legs"]


async def test_builtin_time_and_switch(hass, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass, data=BUILTIN_DATA)
    assert state(hass, "time.leave_jfk_arrive_by").state == "21:00:00"
    assert state(hass, "switch.leave_jfk_active").state == "on"
    assert state(hass, "sensor.leave_jfk_status").state == "ok"
    assert leave_at(hass) == at(19, 44)

    await hass.services.async_call("time", "set_value", {
        "entity_id": "time.leave_jfk_arrive_by", "time": "20:00:00"}, blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "time.leave_jfk_arrive_by").state == "20:00:00"
    assert state(hass, "sensor.leave_jfk_status").state == "late_risk"

    await hass.services.async_call("switch", "turn_off", {
        "entity_id": "switch.leave_jfk_active"}, blocking=True)
    await hass.async_block_till_done()
    assert state(hass, "sensor.leave_jfk_status").state == "idle"
    calls = feeds.call_count
    await advance(hass, freezer, NOW + timedelta(minutes=1))
    assert feeds.call_count == calls                  # off = nothing fetched


async def test_builtin_values_survive_restart(hass, feeds, freezer):
    freezer.move_to(NOW)
    mock_restore_cache(hass, [State("time.leave_jfk_arrive_by", "20:00:00"),
                              State("switch.leave_jfk_active", "off")])
    await setup_entry(hass, data=BUILTIN_DATA)
    assert state(hass, "time.leave_jfk_arrive_by").state == "20:00:00"
    assert state(hass, "switch.leave_jfk_active").state == "off"
    assert state(hass, "sensor.leave_jfk_status").state == "idle"


async def test_helper_entry_has_no_builtin_entities(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    assert state(hass, "time.leave_jfk_arrive_by") is None
    assert state(hass, "switch.leave_jfk_active") is None


async def test_old_minute_tweaks_still_apply(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass, options={"minutes_1": 10})
    assert leave_at(hass) == at(19, 40)


async def configure(hass, flow_id, data):
    return await hass.config_entries.options.async_configure(flow_id, data)


async def test_configure_edits_steps_in_place(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass, options={"minutes_1": 9})
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "steps"
    assert "1. Walk 9 min" in r["description_placeholders"]["legs"]

    # Change step 1 (walk 9 -> 10): the form opens pre-filled.
    r = await configure(hass, r["flow_id"], {"next_step_id": "edit_step"})
    r = await configure(hass, r["flow_id"], {"step": "0", "action": "edit"})
    assert r["step_id"] == "add_walk"
    r = await configure(hass, r["flow_id"], {"minutes": 10, "label": "walk"})
    # Insert a 2-min walk after the ride, then move it to the end, then delete it.
    r = await configure(hass, r["flow_id"], {"next_step_id": "edit_step"})
    r = await configure(hass, r["flow_id"], {"step": "1", "action": "insert_after"})
    assert r["type"] is FlowResultType.MENU and r["step_id"] == "insert"
    r = await configure(hass, r["flow_id"], {"next_step_id": "add_walk"})
    r = await configure(hass, r["flow_id"], {"minutes": 2, "label": "exit"})
    assert "3. Walk 2 min" in r["description_placeholders"]["legs"]
    r = await configure(hass, r["flow_id"], {"next_step_id": "edit_step"})
    r = await configure(hass, r["flow_id"], {"step": "2", "action": "move_down"})
    assert "4. Walk 2 min" in r["description_placeholders"]["legs"]
    r = await configure(hass, r["flow_id"], {"next_step_id": "edit_step"})
    r = await configure(hass, r["flow_id"], {"step": "3", "action": "delete"})
    # Change the ride: same stations, the form opens with them filled in.
    r = await configure(hass, r["flow_id"], {"next_step_id": "edit_step"})
    r = await configure(hass, r["flow_id"], {"step": "1", "action": "edit"})
    assert r["step_id"] == "add_ride"
    r = await configure(hass, r["flow_id"], {"from": "A41", "to": "H03", "lines": ["A"]})
    r = await configure(hass, r["flow_id"], {"next_step_id": "save"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert entry.options["legs"] == [{"walk": 10}] + ROUTE_DATA["legs"][1:]
    assert "minutes_1" not in entry.options
    assert leave_at(hass) == at(19, 40)               # same 19:50 train, 10-min walk


async def test_configure_switch_to_builtin(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await configure(hass, r["flow_id"], {"next_step_id": "settings"})
    r = await configure(hass, r["flow_id"], {"buffer_min": 15})   # helpers cleared
    r = await configure(hass, r["flow_id"], {"next_step_id": "save"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # Built-in time box starts at the helper's time (21:00).
    assert state(hass, "time.leave_jfk_arrive_by").state == "21:00:00"
    assert state(hass, "switch.leave_jfk_active").state == "on"
    assert leave_at(hass) == at(19, 44)


async def test_configure_type_route(hass, helpers, feeds, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await configure(hass, r["flow_id"], {"next_step_id": "type_route"})
    # Pre-filled with the current route as text.
    pre = r["data_schema"].schema
    key = next(k for k in pre if k == "route")
    assert key.description["suggested_value"] == \
        "walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 20"
    r = await configure(hass, r["flow_id"], {
        "route": "walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 30"})
    r = await configure(hass, r["flow_id"], {"next_step_id": "save"})
    await hass.async_block_till_done()
    assert entry.options["legs"][2] == {"fixed": 30, "label": "AirTrain"}


async def test_old_style_entry_fails_cleanly(hass, helpers):
    from homeassistant.config_entries import ConfigEntryState
    entry = MockConfigEntry(domain=DOMAIN, title="Leave JFK",
                            data={"report_entity": "input_datetime.arrive_by"})
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "Delete it and add the route again" in entry.reason
