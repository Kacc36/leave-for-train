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

## 2. Add a route

Settings → Devices & services → Add integration → **Leave for Train**:

1. **Name** (e.g. `JFK`: sensors become `sensor.leave_jfk_*`), the **arrive-by**
   time, and a **buffer** (minutes early you want to be there). No helpers
   needed: the route gets its own *Arrive by* time and *Active* switch.
2. Build the route from your door, in order:
   - **Add a walk**: minutes (label it `transfer` for station-to-station walks).
   - **Add a subway ride**: where you get on and off. Type to search the
     station list. The line is worked out from the two stations; pick lines
     only to narrow it (e.g. only the E where the F also stops). Direction is
     automatic.
   - **Add a fixed time**: AirTrain, bus, anything without live data.
   - **Type the whole route instead**: one line, steps separated by `;`:
     `walk 6; A Jay St-MetroTech > Howard Beach-JFK Airport; AirTrain 20`.
     A ride is `LINES FROM > TO` (lines optional); anything else is
     `LABEL MINUTES`.
   - **Remove the last step** if you make a mistake. **Finish** when done.

Add as many routes as you like; each is its own device.

**Already have helpers?** Open *Advanced* on the first screen and pick a
**Date and/or time** helper and/or a **Toggle** helper instead of the built-in
ones (handy if automations or a calendar already set them).

## 3. Change it later

The route's **Configure** button opens the route editor:

- **Change, move or delete a step**: pick a step, then change it, move it
  up/down, insert a new step before/after it, or delete it.
- **Add a walk / ride / fixed time** at the end.
- **Type the whole route instead**: opens with the current route as text.
- **Buffer and helpers**: clear a helper to switch to the built-in time box or
  switch (it starts at the helper's current time).
- **Save**. Nothing changes until you save.

Set the arrive-by time any day on the route's device page (or put
`time.leave_jfk_arrive_by` and `switch.leave_jfk_active` on a dashboard).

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
| `time.leave_jfk_arrive_by` | when you must be there (only without an arrive-by helper) |
| `switch.leave_jfk_active` | off = fetch nothing, status `idle` (only without a toggle helper) |

Attributes on `time`, `next_option` and `status` include `leg_chain` (one line
per trip), `legs` (each step with start/end times), `first_train`,
`first_train_from`, `first_train_departs`, `arrive`, `on_time`; `status` also has
`arrive_by`, `target`, `feed_age_s` and `errors`.

## How often it updates

At second :00 of every minute (one request per MTA feed the route uses), and
immediately when the arrive-by time or the on/off switch changes. A feed error never
blanks the screen silently: status becomes `no_data` and *stale* turns on.

## Remove

Devices & services → Leave for Train → ⋮ → Delete. Then delete the folder (or
uninstall it in HACS / Marketplace), and any helpers you made for it.

## Updating

After an update (HACS / Marketplace or a new folder), restart Home Assistant
and reload the browser page (Cmd/Ctrl+Shift+R) so the setup screens show the
new text.
