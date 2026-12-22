"""Small tests with numbers that can be checked by hand.

    python -m pytest
"""
import gzip
import json
import os
import sys
from datetime import datetime, timedelta

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, "src")
import ask
import build_database
import export_summary
import refill_plan
from boroughs import find_borough, find_zone, load_boroughs

HEADER = ('"Number","Start date","Start station number","End date","End station","End station number",'
          '"Start station","Bike number","Bike model","Total duration","Total duration (ms)"\n')


def station(number, terminal, name, lat, lon, docks, bikes, empty):
    values = {"TerminalName": terminal, "NbDocks": docks, "NbBikes": bikes,
              "NbEBikes": 0, "NbEmptyDocks": empty}
    return {"id": f"BikePoints_{number}", "commonName": name, "lat": lat, "lon": lon,
            "additionalProperties": [{"key": k, "value": str(v)} for k, v in values.items()]}


@pytest.fixture(scope="module")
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
                    f'"OLD-3","Alpha Street, Soho","9","{model}","20m","1200000"\n')
        number += 1
    # 31 minutes = two started periods. And a faulty bike put straight back: not a trip.
    rows.append(f'"{number}","2025-12-03 12:00","002","2025-12-03 12:31","Beta Street, Soho","002",'
                f'"Beta Street, Soho","9","CLASSIC","31m","1860000"\n')
    rows.append(f'"{number + 1}","2025-12-03 12:00","002","2025-12-03 12:01","Beta Street, Soho","002",'
                f'"Beta Street, Soho","9","CLASSIC","1m","60000"\n')
    with open(folder / "trips" / "1JourneyDataExtractTest.csv", "w") as file:
        file.write(HEADER + "".join(rows))

    path = str(folder / "test.duckdb")
    for _ in range(2):      # building twice must not change anything
        build_database.build(path, str(folder / "raw"), str(folder / "trips"), "2026-12-01", "2026-12-31")
    return path


def one(database, sql):
    with duckdb.connect(database, read_only=True) as db:
        return db.execute(sql).fetchone()


def test_nothing_is_loaded_twice(database):
    assert one(database, "SELECT COUNT(*) FROM station_status")[0] == 4 * 12   # station 5 is skipped
    assert one(database, "SELECT COUNT(*) FROM trips")[0] == 13


def test_price_per_started_half_hour(database):
    assert one(database, "SELECT price_gbp FROM trips WHERE trip_id = 1")[0] == 1.65
    assert one(database, "SELECT price_gbp FROM trips WHERE trip_id = 11")[0] == 3.00
    assert one(database, "SELECT price_gbp FROM trips WHERE trip_id = 13")[0] == 3.30


def test_station_with_new_number_is_matched_by_name(database):
    assert one(database, "SELECT DISTINCT end_station_id FROM trips WHERE trip_id <= 12")[0] == 3


def test_lost_trips(database):
    # Empty 30 of 60 minutes x 12 normal trips = 6 lost trips.
    # Value: half of (10 x 1.65 + 2 x 3.00) = half of 22.50 = 11.25.
    # B has bikes after 15 minutes, so only 15 of 60 minutes are lost if people walk: 3 trips, 5.625.
    share, high, low, gbp, gbp_low = one(database, """
        SELECT empty_share, lost_trips_max, lost_trips_min, lost_gbp_max, lost_gbp_min
        FROM lost_hour WHERE station_id = 1 AND hour = 8 AND day_type = 'weekday'""")
    assert (share, high, low) == pytest.approx((0.5, 6, 3))
    assert (gbp, gbp_low) == pytest.approx((11.25, 5.625))


def test_week_is_five_weekdays(database):
    assert one(database, "SELECT lost_gbp_week FROM station_summary WHERE station_id = 1")[0] == pytest.approx(56.25)


def test_bikes_to_bring_covers_a_bad_day(database):
    # 6 lost trips on average, but the station is empty only half of the time: a bad day needs 12.
    # It has 10 docks, so 10 bikes is all it can take.
    assert one(database, "SELECT bikes_to_bring FROM van_list WHERE station_id = 1 AND day_type = 'weekday'")[0] == 10


def test_full_and_out_of_service(database):
    assert one(database, "SELECT full_share, blocked_returns FROM lost_hour WHERE station_id = 3") == pytest.approx((1, 12))
    assert one(database, "SELECT COUNT(*) FROM lost_hour WHERE station_id = 4")[0] == 0


def test_borough_and_zone():
    boroughs = load_boroughs()
    assert find_borough(51.5130, -0.1340, boroughs) == "Westminster"
    assert find_borough(51.5290, -0.0200, boroughs) == "Tower Hamlets"
    assert find_borough(51.5155, -0.0922, boroughs) == "City of London"
    assert find_zone(51.5130, -0.1340) == "central"
    assert find_zone(51.5290, -0.0200) == "outer"


@pytest.mark.parametrize("sql", [
    "DROP TABLE trips",
    "DELETE FROM trips",
    "SELECT 1; DROP TABLE trips",
    "COPY trips TO 'out.csv'",
    "ATTACH 'other.db'",
    "not sql at all",
])
def test_assistant_refuses_anything_but_one_select(database, sql):
    with pytest.raises(ValueError):
        ask.run_sql(sql, database)


def test_assistant_cannot_read_files(database):
    with pytest.raises(duckdb.Error):
        ask.run_sql("SELECT * FROM read_csv('requirements.txt')", database)


def test_assistant_works_while_the_dashboard_is_reading(database):
    with ask.open_locked(database):
        assert len(ask.run_sql("SELECT name FROM station_summary", database)) == 3


def test_assistant_gets_one_chance_to_fix_its_query(database):
    answers = iter(["SELECT nam FROM station_summary",
                    "SELECT name FROM station_summary ORDER BY loss_rank LIMIT 1"])
    sql, table = ask.ask("Which station loses the most?", database, model=lambda messages: next(answers))
    assert table.iloc[0, 0] == "Alpha Street, Soho"


def test_assistant_admits_what_it_cannot_answer(database):
    assert ask.ask("What is the weather?", database, model=lambda messages: "CANNOT_ANSWER") == (None, None)


def test_small_export_has_the_same_numbers(database, tmp_path):
    small = str(tmp_path / "summary.duckdb")
    export_summary.export(database, small)
    query = "SELECT SUM(lost_gbp_week), SUM(revenue_week) FROM station_summary"
    assert one(small, query) == one(database, query)


def test_plain_answer_is_only_shown_if_its_numbers_are_real():
    table = pd.DataFrame({"name": ["Waterloo Station 3"], "lost_gbp_week": [293.71], "worst_hour": [9], "share": [0.057]})
    question = "Which station loses the most?"
    good = "Waterloo Station 3 loses up to £294 a week, about 6% of its fares. The worst hour is 09:00."
    bad = "Waterloo Station 3 loses up to £350 a week."
    assert ask.explain(question, table, model=lambda messages: good) == good
    assert ask.explain(question, table, model=lambda messages: bad) is None


def make_station(number, lat, docks=30, **hours):
    s = refill_plan.Station(number, f"Station {number}", "Test", lat, -0.10, docks)
    for name, values in hours.items():
        for hour, value in values.items():
            getattr(s, name)[hour] = value
    return s


def test_value_of_a_refill():
    # Hour 9: empty every second day, 10 trips worth 20 pounds lost on average. A bad day needs 20 bikes.
    s = make_station(1, 51.50, empty={9: 0.5}, trips={9: 10}, pounds={9: 20})
    assert s.need(9 * 60) == (20, 20)
    assert s.saving(9 * 60, 10) == 10                   # half the bikes, half the money
    assert s.need(9 * 60 + 30) == (10, 10)              # half the hour is already gone
    assert s.need(12 * 60) == (0, 0)


def test_plan_moves_bikes_from_the_full_station_to_the_empty_one():
    full = make_station(1, 51.500, full={h: 0.9 for h in range(24)})
    empty = make_station(2, 51.505, empty={9: 0.5}, trips={9: 10}, pounds={9: 20})
    route = refill_plan.make_plan([full, empty], "morning", vans=1)[0]
    assert [(stop[1], stop[2].station_id, stop[3], stop[4]) for stop in route] == [("pick up", 1, 15, 15), ("leave", 2, 15, 0)]


def test_plan_never_takes_bikes_from_a_station_that_needs_them():
    both = make_station(1, 51.500, full={h: 0.9 for h in range(24)}, empty={9: 0.5}, trips={9: 10}, pounds={9: 20})
    assert both.spare(8 * 60) == 0
    assert both.spare(13 * 60) == 15
