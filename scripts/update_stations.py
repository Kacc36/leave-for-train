#!/usr/bin/env python3
"""Refresh the bundled station list from MTA's open data (data.ny.gov).

Source: "MTA Subway Stations" dataset 39hk-dx4f (public).
Writes custom_components/leave_for_train/stations.csv with the columns the
integration needs. Run occasionally; stations rarely change.
"""
import csv
import io
import sys
import urllib.request
from pathlib import Path

URL = "https://data.ny.gov/api/views/39hk-dx4f/rows.csv?accessType=DOWNLOAD"
OUT = Path(__file__).resolve().parent.parent / "custom_components/leave_for_train/stations.csv"
KEEP = [("GTFS Stop ID", "stop_id"), ("Stop Name", "name"), ("Borough", "borough"),
        ("Daytime Routes", "routes"), ("Line", "line"),
        ("North Direction Label", "north"), ("South Direction Label", "south")]


def main(src=None):
    text = Path(src).read_text() if src else urllib.request.urlopen(URL, timeout=60).read().decode()
    rows = list(csv.DictReader(io.StringIO(text)))
    with OUT.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow([k for _, k in KEEP])
        for r in sorted(rows, key=lambda r: (r["Stop Name"], r["GTFS Stop ID"])):
            w.writerow([r[c].strip() for c, _ in KEEP])
    print(f"wrote {len(rows)} stations to {OUT}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
