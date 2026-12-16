# Home Assistant setup

Works on any Home Assistant install (OS, Container, Core). Tested against
Home Assistant 2026.10 in the official test harness, and running on 2026.12.

## 1. Install

**Manual:** copy the folder `custom_components/leave_for_train` from this repo
into your Home Assistant `config/custom_components/` folder (create it if it's
missing). With the **Samba share** add-on on a Mac: Finder → Go → Connect to
Server → `smb://homeassistant.local` → `config` share.

**HACS / Marketplace:** add this repository as a custom repository (type:
Integration), then install *Leave for Train*.

Then restart Home Assistant. On the first start HA installs one small Python
package (`gtfs-realtime-bindings`). A log line saying the custom integration
"has not been tested by Home Assistant" is normal for every custom integration.

## 2. Helpers

Settings → Devices & services → Helpers → Create helper:

- **Date and/or time** → *Time*: when you need to be there (e.g. `Arrive by JFK`).
  Pick *Date and time* instead if you want to set an exact day.
- **Toggle** (optional but recommended): e.g. `JFK board`. While it's off, the
  route fetches nothing.

## 3. Add a route

Settings → Devices & services → Add integration → **Leave for Train**:

1. **Name** (e.g. `JFK`: sensors become `sensor.leave_jfk_*`), the arrive-by
   helper, the toggle, and a **buffer** (minutes early you want to be there).
2. Build the route from your door, in order:
   - **Add a walk**: minutes (label it `transfer` for station-to-station walks).
   - **Add a subway ride**: pick the line(s) (several = any of them), then the
     station to get on and off. Only stations on those lines are listed.
     Direction is automatic.
   - **Add a fixed time**: AirTrain, bus, anything without live data.
   - **Remove the last step** if you make a mistake. **Finish** when done.

Add as many routes as you like; each is its own device.

**Change it later:** the route's ⋮ menu → **Configure** to change minutes,
buffer and helpers; **Reconfigure** to change stations or steps.

## Entities (route named JFK)

| Entity | State |
|---|---|
| `sensor.leave_jfk_time` | when to leave (timestamp) |
| `sensor.leave_jfk_countdown` | minutes until then (rounded down) |
| `sensor.leave_jfk_arrival` | arrival at the end of the route |
| `sensor.leave_jfk_next_option` | the next leave time after that |
| `sensor.leave_jfk_status` | `ok`, `late_risk`, `no_chain`, `no_data`, `no_arrive_by`, `idle` |
| `sensor.leave_jfk_feed_age` | age of the oldest feed used, seconds (diagnostic) |
| `binary_sensor.leave_jfk_stale` | on when data isn't live |
| `binary_sensor.leave_jfk_late_risk` | on when no option makes the target |

Attributes on `time`, `next_option` and `status` include `leg_chain` (one line
per trip), `legs` (each step with start/end times), `first_train`,
`first_train_from`, `first_train_departs`, `arrive`, `on_time`; `status` also has
`arrive_by`, `target`, `feed_age_s` and `errors`.

## How often it updates

At second :00 of every minute (one request per MTA feed the route uses), and
immediately when the arrive-by time or the toggle changes. A feed error never
blanks the screen silently: status becomes `no_data` and *stale* turns on.

## Remove

Devices & services → Leave for Train → ⋮ → Delete. Then delete the folder and
the helpers if you like.
