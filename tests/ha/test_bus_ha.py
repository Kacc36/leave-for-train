"""Bus rides inside a test Home Assistant: API key, screens, sensors, no key leaks.

Synthetic line "MTA NYCT_X9+" and stops MTA_9000xx; nothing real.
"""
import json
from datetime import datetime, timedelta

import pytest
from aiohttp import ClientError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.leave_for_train import bustime as bt
from custom_components.leave_for_train import config_flow as cf
from custom_components.leave_for_train import transit_chain as tc
from custom_components.leave_for_train.const import DOMAIN

TZ = tc.TZ
NOW = datetime(2026, 12, 15, 19, 0, tzinfo=TZ)
KEY = "test-key-0123456789abcdef"
LINE = "MTA NYCT_X9+"


def at(h, m):
    return datetime(2026, 12, 15, h, 0, tzinfo=TZ) + timedelta(minutes=m)


def siri(buses, ts=NOW):
    acts = []
    for jid, calls in buses:
        cs = [{"StopPointRef": s, "ExpectedArrivalTime": t.isoformat()} for s, t in calls]
        acts.append({"MonitoredVehicleJourney": {
            "LineRef": LINE, "FramedVehicleJourneyRef": {"DatedVehicleJourneyRef": jid},
            "MonitoredCall": cs[0], "OnwardCalls": {"OnwardCall": cs}}})
    return {"Siri": {"ServiceDelivery": {"ResponseTimestamp": ts.isoformat(),
            "VehicleMonitoringDelivery": [{"VehicleActivity": acts}]}}}


# Bus every 8 min at MTA_900001 from 19:10; 25 min to MTA_900003.
SIRI = siri([(f"j{i}", [("MTA_900001", at(19, 10 + 8 * i)), ("MTA_900003", at(19, 35 + 8 * i))])
             for i in range(5)])
BUS_LEG = {"bus": LINE, "line_name": "X9-SBS", "from": "MTA_900001", "to": "MTA_900003",
           "from_name": "First Av", "to_name": "Terminal Z"}
DATA = {"name": "Airport", "arrive_by_time": "20:30:00", "buffer_min": 10,
        "arrive_by_entity": None, "active_entity": None,
        "bustime_api_key": KEY, "legs": [{"walk": 10}, BUS_LEG]}

ROUTES = {"code": 200, "data": {"list": [
    {"id": LINE, "shortName": "X9-SBS", "longName": "Somewhere - Airport"}], "references": {}}}
NO_ROUTES = {"code": 200, "data": {"list": [], "references": {}}}
STOPS = {"code": 200, "data": {
    "entry": {"stopGroupings": [{"stopGroups": [
        {"name": {"name": "AIRPORT"}, "stopIds": ["MTA_900001", "MTA_900002", "MTA_900003"]},
        {"name": {"name": "DOWNTOWN"}, "stopIds": ["MTA_900013", "MTA_900011"]}]}]},
    "references": {"stops": [{"id": f"MTA_9000{n:02d}", "name": f"STOP {n}"}
                             for n in (1, 2, 3, 11, 13)]}}}


@pytest.fixture(autouse=True)
def clear_caches():
    cf._BUS_LINES.clear()
    cf._BUS_STOPS.clear()
    yield


@pytest.fixture
def bus_api(aioclient_mock):
    aioclient_mock.get(tc.BUSTIME_VM_URL, text=json.dumps(SIRI))
    aioclient_mock.get(bt.routes_url("MTA NYCT"), text=json.dumps(ROUTES))
    aioclient_mock.get(bt.routes_url("MTABC"), text=json.dumps(NO_ROUTES))
    aioclient_mock.get(bt.stops_url(LINE), text=json.dumps(STOPS))
    return aioclient_mock


async def setup_entry(hass, data=DATA, uid="airport"):
    entry = MockConfigEntry(domain=DOMAIN, data=data, title=data["name"], unique_id=uid)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def all_state_text(hass):
    return json.dumps([(s.entity_id, s.state, dict(s.attributes))
                       for s in hass.states.async_all()], default=str)


async def test_bus_route_sensors(hass, bus_api, freezer, caplog):
    freezer.move_to(NOW)
    await setup_entry(hass)
    # Terminal Z by 20:20: j4 boards 19:42 -> 20:07; leave 19:32.
    s = hass.states.get("sensor.leave_airport_status")
    assert s.state == "ok", s.attributes
    assert s.attributes["first_train"] == "X9-SBS" and s.attributes["first_kind"] == "bus"
    assert datetime.fromisoformat(hass.states.get("sensor.leave_airport_time").state) == at(19, 32)
    assert "X9-SBS First Av 19:42 -> Terminal Z 20:07" in s.attributes["leg_chain"]
    assert s.attributes["feed_age_s"] == {"bus X9+": 0}
    # The key went to the MTA, and nowhere else.
    _method, url, _data, _headers = bus_api.mock_calls[-1]
    assert url.query["key"] == KEY and url.query["LineRef"] == LINE
    assert KEY not in all_state_text(hass) and KEY not in caplog.text


async def test_bad_key_shows_error_without_key(hass, aioclient_mock, freezer, caplog):
    freezer.move_to(NOW)
    aioclient_mock.get(tc.BUSTIME_VM_URL, status=403, text=json.dumps({"Siri": {"ServiceDelivery": {
        "VehicleMonitoringDelivery": [{"ErrorCondition": {
            "Description": "API key is not authorized."}}]}}}))
    await setup_entry(hass)
    s = hass.states.get("sensor.leave_airport_status")
    assert s.state == "no_data"
    assert "not authorized" in s.attributes["errors"][0]
    assert hass.states.get("binary_sensor.leave_airport_stale").state == "on"


async def test_network_error_never_leaks_key(hass, aioclient_mock, freezer, caplog):
    freezer.move_to(NOW)
    aioclient_mock.get(tc.BUSTIME_VM_URL,
                       exc=ClientError(f"Cannot connect: {tc.BUSTIME_VM_URL}?key={KEY}"))
    await setup_entry(hass)
    s = hass.states.get("sensor.leave_airport_status")
    assert s.state == "no_data" and "***" in s.attributes["errors"][0]
    assert KEY not in all_state_text(hass) and KEY not in caplog.text


async def test_no_key_is_no_data(hass, aioclient_mock, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass, {**DATA, "bustime_api_key": None})
    s = hass.states.get("sensor.leave_airport_status")
    assert s.state == "no_data" and "API key" in s.attributes["errors"][0]
    assert aioclient_mock.call_count == 0


async def test_add_bus_in_setup_screens(hass, bus_api):
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await flow.async_configure(r["flow_id"], {
        "name": "Airport", "arrive_by_time": "20:30:00", "buffer_min": 10})
    assert "add_bus" in r["menu_options"]
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_walk"})
    r = await flow.async_configure(r["flow_id"], {"minutes": 10, "label": "walk"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_bus"})
    assert r["step_id"] == "bus_key"                    # no key anywhere yet
    r = await flow.async_configure(r["flow_id"], {"bustime_api_key": f"  {KEY} "})
    assert r["step_id"] == "bus_line"
    opts = r["data_schema"].schema["line"].config["options"]
    assert opts == [{"value": LINE, "label": "X9-SBS · Somewhere - Airport"}]
    bad = await flow.async_configure(r["flow_id"], {"line": "Q999"})
    assert "Q999" in bad["description_placeholders"]["problem"]
    r = await flow.async_configure(r["flow_id"], {"line": "x9-sbs"})   # typed name works
    assert r["step_id"] == "bus_stops"
    labels = [o["label"] for o in r["data_schema"].schema["from"].config["options"]]
    assert labels[0] == "Stop 1 (toward Airport)" and labels[-1] == "Stop 11 (toward Downtown)"
    swap = await flow.async_configure(r["flow_id"], {"from": "MTA_900003", "to": "MTA_900001"})
    assert "swap" in swap["description_placeholders"]["problem"]
    mixed = await flow.async_configure(r["flow_id"], {"from": "MTA_900001", "to": "MTA_900011"})
    assert "same direction" in mixed["description_placeholders"]["problem"]
    r = await flow.async_configure(r["flow_id"], {"from": "MTA_900001", "to": "MTA_900003"})
    assert r["step_id"] == "legs"
    assert "2. X9-SBS bus Stop 1 -> Stop 3" in r["description_placeholders"]["legs"]
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "finish"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["data"]["bustime_api_key"] == KEY
    assert r["data"]["legs"][1] == {"bus": LINE, "line_name": "X9-SBS", "from": "MTA_900001",
                                    "to": "MTA_900003", "from_name": "Stop 1", "to_name": "Stop 3"}


async def test_bad_key_is_refused(hass, aioclient_mock):
    aioclient_mock.get(bt.routes_url("MTA NYCT"), status=403, text="denied")
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await flow.async_configure(r["flow_id"], {
        "name": "Airport", "arrive_by_time": "20:30:00", "buffer_min": 10})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_bus"})
    r = await flow.async_configure(r["flow_id"], {"bustime_api_key": KEY})
    assert r["step_id"] == "bus_key"
    assert "did not accept" in r["description_placeholders"]["problem"]
    assert KEY not in r["description_placeholders"]["problem"]


async def test_second_route_reuses_key_and_subway_route_stores_none(hass, bus_api, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass)
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await flow.async_configure(r["flow_id"], {
        "name": "Back", "arrive_by_time": "09:00:00", "buffer_min": 0})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_bus"})
    assert r["step_id"] == "bus_line"                  # key reused, not asked again
    # ...but a route that ends up with no bus ride doesn't keep a copy.
    r = await flow.async_configure(r["flow_id"], {"line": LINE})
    r = await flow.async_configure(r["flow_id"], {"from": "MTA_900001", "to": "MTA_900003"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "type_route"})
    r = await flow.async_configure(r["flow_id"], {"route": "walk 6; L Bedford Av > 1 Av"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "finish"})
    assert "bustime_api_key" not in r["data"]


async def test_configure_edit_bus_and_key(hass, bus_api, freezer):
    freezer.move_to(NOW)
    entry = await setup_entry(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "type_route"})
    pre = next(k for k in r["data_schema"].schema if k == "route").description["suggested_value"]
    assert pre == "walk 10; bus X9-SBS: First Av > Terminal Z"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"route": "walk 5; " + pre.split("; ")[1]})
    # Edit the bus ride: line pre-picked, then new stops.
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "edit_step"})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"step": "1", "action": "edit"})
    assert r["step_id"] == "bus_line"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"line": LINE})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"from": "MTA_900002", "to": "MTA_900003"})
    # Settings: an empty key field keeps the key; it is never shown back.
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "settings"})
    assert r["description_placeholders"]["bus_key"] == "set"
    assert KEY not in json.dumps(str(r["data_schema"].schema))
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"buffer_min": 10})
    r = await hass.config_entries.options.async_configure(r["flow_id"], {"next_step_id": "save"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["bustime_api_key"] == KEY
    assert entry.options["legs"] == [{"walk": 5}, {**BUS_LEG, "from": "MTA_900002", "from_name": "Stop 2",
                                                   "to_name": "Stop 3"}]


async def test_stop_list_failure_keeps_the_route(hass, aioclient_mock):
    aioclient_mock.get(bt.routes_url("MTA NYCT"), text=json.dumps(ROUTES))
    aioclient_mock.get(bt.routes_url("MTABC"), text=json.dumps(NO_ROUTES))
    aioclient_mock.get(bt.stops_url(LINE), exc=ClientError(f"boom key={KEY}"))
    flow = hass.config_entries.flow
    r = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    r = await flow.async_configure(r["flow_id"], {
        "name": "Airport", "arrive_by_time": "20:30:00", "buffer_min": 10})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_walk"})
    r = await flow.async_configure(r["flow_id"], {"minutes": 10, "label": "walk"})
    r = await flow.async_configure(r["flow_id"], {"next_step_id": "add_bus"})
    r = await flow.async_configure(r["flow_id"], {"bustime_api_key": KEY})
    r = await flow.async_configure(r["flow_id"], {"line": LINE})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "bus_line"
    problem = r["description_placeholders"]["problem"]
    assert "boom" in problem and KEY not in problem


async def test_far_target_shows_estimate(hass, bus_api, freezer):
    freezer.move_to(NOW)
    await setup_entry(hass, {**DATA, "arrive_by_time": "23:30:00"})
    # Latest live bus: leave 19:32, off 20:07 (35 min). Target 23:20 -> leave ~22:45.
    s = hass.states.get("sensor.leave_airport_status")
    assert s.state == "estimate"
    assert s.attributes["estimate"] is True
    assert datetime.fromisoformat(s.attributes["live_from"]) == at(22, 45) - timedelta(minutes=32)
    assert datetime.fromisoformat(hass.states.get("sensor.leave_airport_time").state) == at(22, 45)
    assert hass.states.get("sensor.leave_airport_countdown").state == "225"
    assert hass.states.get("binary_sensor.leave_airport_late_risk").state == "off"
