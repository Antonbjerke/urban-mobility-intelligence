"""Create SIMULATED station history, so the project can be tried without the collected data.

    python src/download_trips.py
    python tools/make_demo_data.py
    python src/build_database.py --demo

Real:      the stations (live from TfL) and every bike movement (TfL journeys, 1-14 Dec 2025).
Simulated: how many bikes each station held at the start, and when vans refilled or emptied it.
The files have exactly the same format as the ones src/collector.py saves.
"""
import csv
import glob
import gzip
import json
import os
import random
from collections import defaultdict
from datetime import datetime, timedelta

import requests

OUT_DIR = "data/demo_raw"
SOURCE_START = datetime(2025, 12, 1)    # a Monday
DEMO_START = datetime(2026, 11, 30)     # also a Monday
DAYS = 14
STEP_MINUTES = 5
# Chance per 5 minutes that a van fixes an empty or a full station (half as often at night).
# Gives about 23 empty and 17 full stations per snapshot. The live feed showed 24 empty and
# 71 full on 19 November, 34 empty and 29 full on 22 December 2026, so this is on the low side.
VAN_CHANCE_EMPTY = 0.006
VAN_CHANCE_FULL = 0.002


def step_of(text):
    minutes = (datetime.strptime(text, "%Y-%m-%d %H:%M") - SOURCE_START).total_seconds() / 60
    return int(minutes // STEP_MINUTES)


def read_movements():
    """Net change in bikes per station number and 5-minute step."""
    change = defaultdict(int)
    for path in glob.glob("data/trips/433*.csv"):
        with open(path, newline="") as file:
            for row in csv.DictReader(file):
                change[row["Start station number"], step_of(row["Start date"])] -= 1
                if row["End date"]:
                    change[row["End station number"], step_of(row["End date"])] += 1
    return change


def main():
    random.seed(7)
    os.makedirs(OUT_DIR, exist_ok=True)
    api = requests.get("https://api.tfl.gov.uk/BikePoint", timeout=30).json()
    change = read_movements()

    stations = []
    for s in api:
        p = {x["key"]: x for x in s["additionalProperties"]}
        docks, bikes = int(p["NbDocks"]["value"]), int(p["NbBikes"]["value"])
        broken = max(docks - bikes - int(p["NbEmptyDocks"]["value"]), 0)
        stations.append({"json": s, "props": p, "terminal": p["TerminalName"]["value"],
                         "room": docks - broken, "bikes": min(bikes, docks - broken),
                         "ebikes": int(p["NbEBikes"]["value"])})

    empty_total = full_total = 0
    steps = DAYS * 24 * 60 // STEP_MINUTES
    for step in range(steps):
        now = DEMO_START + timedelta(minutes=step * STEP_MINUTES)
        pace = 1 if 6 <= now.hour < 22 else 0.5
        for s in stations:
            s["bikes"] += change.get((s["terminal"], step), 0)
            # These journeys really happened. If the station runs out of bikes or docks,
            # staff must have been there first, so a few bikes are delivered or collected.
            if s["bikes"] < 0:
                s["bikes"] = random.randint(0, 2)
            elif s["bikes"] > s["room"]:
                s["bikes"] = s["room"] - random.randint(0, 2)
            if s["bikes"] == 0 and random.random() < VAN_CHANCE_EMPTY * pace:
                s["bikes"] = round(s["room"] * random.uniform(0.25, 0.5))
            elif s["bikes"] == s["room"] and random.random() < VAN_CHANCE_FULL * pace:
                s["bikes"] = round(s["room"] * random.uniform(0.5, 0.75))

            ebikes = min(s["ebikes"], s["bikes"])
            s["props"]["NbBikes"]["value"] = str(s["bikes"])
            s["props"]["NbEmptyDocks"]["value"] = str(s["room"] - s["bikes"])
            s["props"]["NbEBikes"]["value"] = str(ebikes)
            s["props"]["NbStandardBikes"]["value"] = str(s["bikes"] - ebikes)
            empty_total += s["bikes"] == 0
            full_total += s["bikes"] == s["room"]

        with gzip.open(f"{OUT_DIR}/bikepoint_{now:%Y-%m-%d_%H%M}.json.gz", "wt", compresslevel=1) as file:
            json.dump(api, file)
        if step % 288 == 0:
            print(f"day {step // 288 + 1} of {DAYS}")

    print(f"average per snapshot: {empty_total / steps:.0f} empty, {full_total / steps:.0f} full")


if __name__ == "__main__":
    main()
