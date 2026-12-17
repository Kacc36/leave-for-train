# Leave for Train

**When should I leave?** A live NYC subway and bus leave-time planner for Home
Assistant (and the command line). You describe your trip as steps: walk, take a
train, transfer, ride a bus, add fixed time for things like the AirTrain.
It chains **live MTA train and bus predictions leg by leg** to tell you the latest time
you can leave home and still arrive on time.

```
LEAVE 7:42
in 12 min
arrive 8:45 · by 9:00
```

- **Live, end to end.** Each subway leg uses the *same train's* real-time
  departure and arrival from MTA GTFS-Realtime: no average ride times. A
  delayed first train that misses your connection, or a slow second train,
  moves the answer.
- **Your route, your stations.** Any number of steps. Transfers the MTA's own
  planners don't know about (a short street walk between two stations) work fine.
- **Honest.** If the data is old or a feed is down, it says so. If no option
  gets you there on time, it shows the earliest arrival and flags it late.
- **No API key for the subway.** MTA subway feeds are free and open. Bus rides
  use MTA Bus Time, which needs a free API key; you paste it into Home
  Assistant once and it never shows up in sensors or logs.
- **Polite.** One request per feed per minute, and nothing at all while the route's
  on/off switch is off.

Live legs: every subway line (including shuttles and SIR) and every MTA bus
line (local, Select Bus, express). Anything else can be a fixed-time step.

## How it works

For each upcoming train of your first ride (only trains that stop at your
"from" station *before* your "to" station count, so direction is automatic):

1. take that train's live departure and arrival,
2. add the next walk/fixed step,
3. catch the first train of the next ride that leaves after you get there,
   using *its* live arrival, and so on to the end,
4. leave time = first train's departure minus the steps before it.

It then shows the **latest leave time that arrives by your target**
(arrive-by time minus your buffer), plus the next option as a fallback. When a
leave time passes, it moves on to the next one instead of counting below zero.

## Home Assistant

See **[docs/home-assistant.md](docs/home-assistant.md)**. Short version:

1. Copy `custom_components/leave_for_train` into your HA `config/custom_components/`
   (or add this repo as a custom repository in HACS / Marketplace), restart.
2. Settings → Devices & services → Add integration → **Leave for Train**: name,
   arrive-by time, buffer. Then add the steps (pick stations from a searchable
   list; the line is worked out for you), or type the whole route on one line:
   `walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 20`.
3. Edit any step later under **Configure**.

Each route gets a device `Leave <name>` with its own **Arrive by** time and
**Active** switch (no helpers needed), sensors for leave time, countdown,
arrival, next option, status, feed age, plus *stale* and *late risk* flags.

## Command line

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

.venv/bin/python leave.py --stations "union sq"            # find stations
.venv/bin/python leave.py --list                           # your routes
.venv/bin/python leave.py --route jfk --by 09:00           # plan
.venv/bin/python leave.py --route jfk --by 09:00 --json
```

Example output:

```
JFK: arrive by 22:19 (target 22:04)  now 20:19:27  feed age: ace 9s
LEAVE 20:45  in 26 min  arrive 21:41  OK
walk 6 -> A Jay St-MetroTech 20:51 -> Howard Beach-JFK Airport 21:21 -> AirTrain 20
Next option leave 21:12, arrive 22:07, late
```

### Your routes file

Copy `routes.example.json` to **`routes.local.json`** (git ignores it, so your
home station never ends up in a commit) and edit:

```json
{
  "routes": {
    "jfk": {
      "name": "JFK",
      "buffer_min": 15,
      "legs": [
        {"walk": 6},
        {"ride": ["A"], "from": "Jay St-MetroTech", "to": "Howard Beach-JFK Airport"},
        {"fixed": 20, "label": "AirTrain"}
      ]
    }
  }
}
```

| Step | Meaning |
|---|---|
| `{"walk": 6}` | 6 minutes on foot (optional `"label": "transfer"`) |
| `{"fixed": 20, "label": "AirTrain"}` | any constant time without live data |
| `{"ride": ["N", "W"], "from": "...", "to": "..."}` | subway ride on any of these lines; stations by name or GTFS stop ID (`--stations` shows both) |
| `{"bus": "MTA NYCT_B63", "from": "MTA_308214", "to": "MTA_308220"}` | bus ride; Bus Time line ID and stop IDs (one ID per direction; easiest to set up in HA, which looks them up). Optional `line_name`, `from_name`, `to_name` for display |

For bus rides on the command line, set your Bus Time API key in the
environment: `MTA_BUSTIME_KEY=... python leave.py --route ...` (it is never printed).

`buffer_min`: how many minutes before the arrive-by time you want to be there.

## Behaviour details

- **Stale**: any feed older than 120 s, or unreadable.
- **Far-off targets (estimate)**: live data only covers trains and buses
  already running (about an hour for the subway, one trip of the line for a
  bus). When every live option would get you there more than 15 minutes early,
  status is `estimate`: the leave time is the current trip length counted back
  from your target, and `live_from` says about when live data takes over.
  It may be off by up to one train/bus gap until then.
- **Countdown** is rounded down: it never shows more time than you have.
- **Arrive-by `HH:MM`** means today; if that's more than 6 h ago, tomorrow (so
  01:30 works late at night). In HA, a date+time helper is used exactly.
- Skipped stops and cancelled trips are ignored.
- The station list (`stations.csv`) comes from MTA's open data; refresh it with
  `python scripts/update_stations.py`.

## Development

```sh
.venv/bin/python -m pytest -q --ignore=tests/ha          # planner, stations, CLI

# Home Assistant tests (Python 3.14 via uv)
uv venv .venv-ha --python 3.14
uv pip install --python .venv-ha/bin/python pytest-homeassistant-custom-component gtfs-realtime-bindings
.venv-ha/bin/python -m pytest tests/ha -q -o asyncio_mode=auto
```

`custom_components/leave_for_train/transit_chain.py`, `stations.py` and
`routes.py` have no Home Assistant imports; the CLI uses them directly.

## Data and disclaimer

Real-time data: MTA GTFS-Realtime subway feeds and MTA Bus Time. Station list: "MTA Subway
Stations" on data.ny.gov. This project is not affiliated with or endorsed by
the MTA. Real-time data can be wrong; leave yourself a margin.
