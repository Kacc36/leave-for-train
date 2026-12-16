#!/usr/bin/env python3
"""When should I leave? Live NYC subway leave-time planner (command line).

  python leave.py --route jfk --by 09:00        plan a route
  python leave.py --route jfk --by 09:00 --json  machine-readable
  python leave.py --stations "union sq"          find station names / IDs
  python leave.py --stations "" --line E         every station on a line
  python leave.py --list                         routes in your config

Routes come from routes.local.json (yours, not committed) if it exists,
otherwise routes.example.json. See README for the format.

Bus rides need an MTA Bus Time API key in the environment variable
MTA_BUSTIME_KEY (it is never printed).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import warnings
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Sequence

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "custom_components" / "leave_for_train"))

import routes as rc  # noqa: E402
import stations as st  # noqa: E402
import transit_chain as tc  # noqa: E402


def default_config() -> Path:
    local = ROOT / "routes.local.json"
    return local if local.exists() else ROOT / "routes.example.json"


def load_routes(path: Path) -> Dict[str, dict]:
    data = json.loads(path.read_text())
    return data.get("routes", {})


def fetch_and_plan(route: tc.Route, arrive_by_hhmm: str, session=None,
                   bus_key: Optional[str] = None) -> tc.Plan:
    if bus_key is None:
        bus_key = os.environ.get("MTA_BUSTIME_KEY", "").strip()
    snaps: Dict[str, Optional[tc.FeedSnapshot]] = {}
    errors = []
    for url in route.feeds:
        try:
            snaps[url] = tc.fetch_feed(url, session, bus_key=bus_key)
        except Exception as exc:  # report, don't crash
            snaps[url] = None
            msg = tc.redact(str(exc), bus_key)
            errors.append(f"{tc.feed_name(url)} feed: {type(exc).__name__}: {msg}")
    now = datetime.now(tc.TZ)
    return tc.plan(route, snaps, now, tc.resolve_arrive_by(arrive_by_hhmm, now), errors)


def main(argv: Optional[Sequence[str]] = None) -> int:
    warnings.filterwarnings("ignore", message=".*OpenSSL.*")  # macOS LibreSSL noise
    ap = argparse.ArgumentParser(description="Live NYC subway and bus leave-time planner.")
    ap.add_argument("--route", help="route key from the config file")
    ap.add_argument("--by", help="arrive-by time HH:MM (New York time)")
    ap.add_argument("--config", type=Path, help="routes JSON (default: routes.local.json, "
                                                "else routes.example.json)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--list", action="store_true", help="list routes in the config")
    ap.add_argument("--stations", metavar="TEXT", help="search stations by name")
    ap.add_argument("--line", help="with --stations: only this line")
    a = ap.parse_args(argv)

    if a.stations is not None:
        want = a.stations.lower()
        pool = st.for_lines([a.line.upper()]) if a.line else st.all_stations()
        hits = [s for s in pool if want in s.name.lower()]
        for s in hits:
            print(f"{s.stop_id:4}  {s.label}   [north = {s.north}, south = {s.south}]")
        print(f"{len(hits)} station(s)")
        return 0

    path = a.config or default_config()
    routes = load_routes(path)
    if a.list:
        print(f"Routes in {path.name}:")
        for key, r in routes.items():
            print(f"  {key}: {r.get('name', key)}  "
                  + " -> ".join(rc.describe_leg(l) for l in r.get("legs", [])))
        return 0

    if not a.by:
        ap.error("--by HH:MM is required (or use --list / --stations)")
    try:
        tc.resolve_arrive_by(a.by, datetime.now(tc.TZ))
    except ValueError:
        ap.error("--by must be HH:MM, e.g. 09:00")
    key = a.route or (next(iter(routes)) if len(routes) == 1 else None)
    if key not in routes:
        ap.error(f"--route must be one of: {', '.join(routes) or '(none in ' + path.name + ')'}")
    try:
        route = rc.route_from_dict(routes[key], key)
    except rc.RouteConfigError as e:
        print(f"Route config error in {path.name}: {e}", file=sys.stderr)
        return 2
    p = fetch_and_plan(route, a.by)
    print(json.dumps(tc.plan_to_dict(p), indent=2) if a.json else tc.format_plan(p))
    return 0 if p.status in ("OK", "LATE_RISK") and not p.stale else 1


if __name__ == "__main__":
    sys.exit(main())
