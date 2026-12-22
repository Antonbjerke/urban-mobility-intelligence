"""A tiny database where every number can be checked by hand. Used by all the tests."""
import gzip
import json
import os
import sys
from datetime import datetime, timedelta

import duckdb
import pytest

sys.path.insert(0, "src")
import build_database

HEADER = ('"Number","Start date","Start station number","End date","End station","End station number",'
          '"Start station","Bike number","Bike model","Total duration","Total duration (ms)"\n')


def station(number, terminal, name, lat, lon, docks, bikes, empty):
    values = {"TerminalName": terminal, "NbDocks": docks, "NbBikes": bikes,
              "NbEBikes": 0, "NbEmptyDocks": empty}
    return {"id": f"BikePoints_{number}", "commonName": name, "lat": lat, "lon": lon,
            "additionalProperties": [{"key": k, "value": str(v)} for k, v in values.items()]}


@pytest.fixture(scope="session")
def database(tmp_path_factory):
    """One Wednesday, 08:00 to 09:00, twelve snapshots.

    A is empty the first 30 minutes. B, 110 m away, is empty only the first 15.
    C is far away, always full. D reports 0 bikes and 0 free docks: out of service.
    """
    folder = tmp_path_factory.mktemp("data")
    os.makedirs(folder / "raw")
    os.makedirs(folder / "trips")
    start = datetime(2026, 12, 2, 8, 0)
    for i in range(12):
        stations = [
            station(1, "001", "Alpha Street , Soho", 51.5130, -0.1340, 10, 0 if i < 6 else 5, 10 if i < 6 else 5),
            station(2, "002", "Beta Street, Soho", 51.5140, -0.1340, 10, 0 if i < 3 else 4, 10 if i < 3 else 6),
            station(3, "STAT-3", "Gamma Road, Bow", 51.5290, -0.0200, 10, 8, 0),
            station(4, "004", "Delta Road, Bow", 51.5300, -0.0210, 10, 0, 0),
            station(5, "005", "Broken, Bow", 51.5310, -0.0220, 10, 12, 0),
        ]
        time = start + timedelta(minutes=5 * i)
        with gzip.open(folder / "raw" / f"bikepoint_{time:%Y-%m-%d_%H%M}.json.gz", "wt") as file:
            json.dump(stations, file)

    # One Wednesday a year earlier: 12 trips from A between 8 and 9, ten classic and two e-bikes.
    rows, number = [], 1
    for i in range(12):
        model = "PBSC_EBIKE" if i >= 10 else "CLASSIC"
        rows.append(f'"{number}","2025-12-03 08:{i:02d}","001","2025-12-03 08:{i + 20:02d}","Gamma Road, Bow",'
                    f'"OLD-3","Alpha Street, Soho","{i}","{model}","20m","1200000"\n')
        number += 1
    # Bike 0 ended its trip at C, but starts here at B: a van carried it.
    rows.append(f'"{number}","2025-12-03 12:00","002","2025-12-03 12:31","Beta Street, Soho","002",'
                f'"Beta Street, Soho","0","CLASSIC","31m","1860000"\n')
    # A faulty bike put straight back is not a trip.
    rows.append(f'"{number + 1}","2025-12-03 12:00","002","2025-12-03 12:01","Beta Street, Soho","002",'
                f'"Beta Street, Soho","99","CLASSIC","1m","60000"\n')
    # Number 004 belonged to another station in another part of London last year: no match.
    # Some names and numbers in TfL's files have something extra at the end.
    rows.append(f'"{number + 2}","2025-12-03 12:00","004","2025-12-03 12:20","Beta Street, Soho_OLD","0024444",'
                f'"Omega Road, Chelsea","98","CLASSIC","20m","1200000"\n')
    # More than 24 hours is a lost bike, not a trip.
    rows.append(f'"{number + 3}","2025-12-03 12:00","002","2025-12-04 13:00","Beta Street, Soho","002",'
                f'"Beta Street, Soho","97","CLASSIC","25h","90000000"\n')
    with open(folder / "trips" / "1JourneyDataExtractTest.csv", "w") as file:
        file.write(HEADER + "".join(rows))

    path = str(folder / "test.duckdb")
    for _ in range(2):      # building twice must not change anything
        build_database.build(path, str(folder / "raw"), str(folder / "trips"), "2026-12-01", "2026-12-31")
    return path
