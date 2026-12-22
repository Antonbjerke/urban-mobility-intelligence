import requests
import os
import json
import gzip
import time
from datetime import datetime, timezone

MAX_DATA_AGE_MINUTES = 60
COLLECTION_INTERVAL_SECONDS = 300


def save_snapshot(stations):
    now = datetime.now(timezone.utc)
    timestamp = now.strftime("%Y-%m-%d_%H%M")

    os.makedirs("data/raw", exist_ok=True)

    filename = f"data/raw/bikepoint_{timestamp}.json.gz"
    with gzip.open(filename, "wt") as file:
        json.dump(stations, file)

    return filename


def data_age_minutes(stations):
    now = datetime.now(timezone.utc)
    newest = None

    for station in stations:
        for p in station["additionalProperties"]:
            if p["key"] == "NbBikes":
                modified = datetime.fromisoformat(p["modified"])
                if newest is None or modified > newest:
                    newest = modified

    age = now - newest
    return age.total_seconds() / 60


def clean_station(api_station):
    docks = 0
    bikes = 0
    empty_docks = 0
    name = api_station["commonName"]

    for p in api_station["additionalProperties"]:
        if p["key"] == "NbBikes":
            bikes = int(p["value"])
        elif p["key"] == "NbDocks":
            docks = int(p["value"])
        elif p["key"] == "NbEmptyDocks":
            empty_docks = int(p["value"])

    return {"name": name,
            "docks": docks,
            "bikes": bikes,
            "empty_docks": empty_docks
            }


def fill_rate(station):
    return station["bikes"] / station["docks"] * 100


def status(station):
    rate = fill_rate(station)
    if station["bikes"] == 0:
        return "EMPTY"
    elif station["empty_docks"] == 0:
        return "FULL"
    elif rate < 20:
        return "LOW"
    return "OK"


def log(message):
    now = datetime.now(timezone.utc)
    timestamp = now.strftime("%Y-%m-%d %H:%M")
    line= f"{timestamp} UTC | {message}"
    print(line)


def run_once():
    try:
        response = requests.get("https://api.tfl.gov.uk/BikePoint", timeout=30)
    except requests.exceptions.RequestException as error:
        log(f"NET ERR | connection lost | not saved")
        return

    if response.status_code != 200:
        log(f"API ERR | status {response.status_code} | not saved")
    else:
        stations = response.json()
        data_age = data_age_minutes(stations)
        if data_age > MAX_DATA_AGE_MINUTES:
            log(f"STALE | age {data_age:.1f} min | not saved")
        else:
            filename = save_snapshot(stations)

            london = []
            skipped = 0
            for s in stations:
                cleaned = clean_station(s)
                docks = cleaned["docks"]
                bikes = cleaned["bikes"]

                if docks <= 0 or bikes > docks:
                    skipped = skipped + 1
                    continue

                london.append(cleaned)

            total_bikes = sum(station["bikes"] for station in london)

            full = 0
            empty = 0
            for station in london:
                level = status(station)
                if level == "EMPTY":
                    empty = empty + 1
                elif level == "FULL":
                    full = full + 1
            log(f"OK | age {data_age:.1f} min | {len(london)} stations |"
                f" {total_bikes} bikes | {empty} empty | {full} full |"
                f" {skipped} skipped")


if __name__ == "__main__":
    while True:
        try:
            run_once()
        except Exception as error:
            log(f"CRASH | {type(error).__name__}: {error} | run failed")
        time.sleep(COLLECTION_INTERVAL_SECONDS)
