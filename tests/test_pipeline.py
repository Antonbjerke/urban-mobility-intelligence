"""Raw files -> clean tables -> summary tables.

    python -m pytest
"""
import gzip
import json

import build_database
import build_site
import check_data
import check_forecast
import check_plan
import duckdb
import export_summary
import pytest
import van_stops
from boroughs import find_borough, find_zone, load_boroughs
from conftest import station


def one(database, sql):
    with duckdb.connect(database, read_only=True) as db:
        return db.execute(sql).fetchone()


def test_nothing_is_loaded_twice(database):
    assert one(database, "SELECT COUNT(*) FROM station_status")[0] == 4 * 12   # station 5 is skipped
    assert one(database, "SELECT COUNT(*) FROM trips")[0] == 14


def test_station_with_new_number_is_matched_by_name(database):
    assert one(database, "SELECT DISTINCT end_station_id FROM trips WHERE trip_id <= 12")[0] == 3


def test_reused_number_in_another_area_is_not_a_match(database):
    assert one(database, "SELECT start_station_id, end_station_id FROM trips WHERE trip_id = 15") == (None, 2)


def test_lost_trips(database):
    # A is empty 30 of 60 minutes x 12 normal trips = 6 customers turned away. That is the high answer.
    # The first 15 minutes B is empty too, and no other bike is near: all 3 customers give up.
    # The next 15 minutes B, 111 metres away, has bikes: 111 x 0.194% = 22% of 3 customers give up.
    share, high, likely, low = one(database, """
        SELECT empty_share, lost_trips_high, lost_trips, lost_trips_low
        FROM lost_hour WHERE station_id = 1 AND hour = 8 AND day_type = 'weekday'""")
    assert (share, high, low) == pytest.approx((0.5, 6, 3))
    assert likely == pytest.approx(3 + 3 * 111.2 * 0.00194, abs=0.01)


def test_week_is_five_weekdays_and_a_trip_is_worth_the_average_income(database):
    trips, pounds = one(database, "SELECT lost_trips_week, lost_gbp_week FROM station_summary WHERE station_id = 1")
    assert trips == pytest.approx(5 * 3.647, abs=0.05)
    assert pounds == pytest.approx(trips * 9.6 / 9.0)


def test_one_bad_day_is_not_enough_for_the_refill_list(database):
    assert one(database, "SELECT COUNT(*) FROM refill_list")[0] == 0


def test_bikes_unused_for_the_rest_of_the_day_are_spare(database):
    assert one(database, "SELECT bikes FROM spare_bikes WHERE station_id = 3 AND hour = 8")[0] == 8
    assert one(database, "SELECT bikes FROM spare_bikes WHERE station_id = 1 AND hour = 8")[0] == 0


def test_bike_that_starts_somewhere_else_was_carried_by_van(database):
    assert one(database, "SELECT taken_away, brought_in FROM moved_bikes WHERE station_id = 3") == (1, 0)
    assert one(database, "SELECT taken_away, brought_in FROM moved_bikes WHERE station_id = 2") == (0, 1)


def test_repairs_and_stations_side_by_side_do_not_count_as_refilling():
    def moved(pause_days, metres, start=1):
        db = summary([("2026-12-02 08:00", 5)], ["2025-12-03 08:10"], metres=metres)
        db.execute("INSERT INTO trips VALUES (99, '1', ?, 1, ?, ?, 10, 'classic')", [start] + [f"2025-12-0{3 + pause_days} 09:00"] * 2)
        db.execute(build_database.read_sql("04_summary.sql"))
        return db.execute("SELECT SUM(taken_away) > 0 FROM moved_bikes").fetchone()[0]
    assert moved(pause_days=1, metres=400)              # ended its trip at station 2, starts the next day at station 1
    assert not moved(pause_days=1, metres=400, start=2)
    assert not moved(pause_days=5, metres=400)
    assert not moved(pause_days=1, metres=80)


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


def test_data_check_runs_on_a_small_database(database, capsys):
    check_data.check(database)
    assert "days_empty" in capsys.readouterr().out


def test_small_export_has_the_same_numbers(database, tmp_path):
    for add_results in (check_plan.check, van_stops.main, check_forecast.check):
        add_results(database)
    small = str(tmp_path / "summary.duckdb")
    export_summary.export(database, small)
    query = "SELECT SUM(lost_gbp_week), SUM(trips_week) FROM station_summary"
    assert one(small, query) == one(database, query)


def test_failed_export_keeps_the_last_good_file(database, tmp_path):
    small = tmp_path / "summary.duckdb"
    small.write_text("the last good file")
    with pytest.raises(SystemExit):
        export_summary.export(str(tmp_path / "missing.duckdb"), str(small))
    assert small.read_text() == "the last good file"


def test_public_page_is_never_built_from_demo_data(tmp_path):
    path = str(tmp_path / "demo.duckdb")
    with duckdb.connect(path) as db:
        db.execute("CREATE TABLE build_info AS SELECT true AS is_demo")
    with pytest.raises(SystemExit):
        build_site.build(path)


# ---------------------------------------------------------------- Loading files that are not as they should be
def write_snapshot(folder, name, stations):
    with gzip.open(folder / name, "wt") as file:
        json.dump(stations, file)


def test_damaged_snapshot_is_skipped_and_loaded_once_it_is_repaired(tmp_path, capsys):
    good = [station(1, "001", "Alpha Street, Soho", 51.5, -0.1, 10, 3, 7)]
    renamed = json.loads(json.dumps(good).replace("NbEmptyDocks", "EmptyDocks"))        # as if TfL changes a name
    twice = [dict(good[0], additionalProperties=good[0]["additionalProperties"] * 2)]   # this has happened
    write_snapshot(tmp_path, "bikepoint_2026-12-02_0800.json.gz", good)
    write_snapshot(tmp_path, "bikepoint_2026-12-02_0805.json.gz", [])
    write_snapshot(tmp_path, "bikepoint_2026-12-02_0810.json.gz", renamed)
    write_snapshot(tmp_path, "bikepoint_2026-12-02_0815.json.gz", twice)
    (tmp_path / "bikepoint_2026-12-02_0820.json.gz").write_bytes(b"cut off")
    write_snapshot(tmp_path, "bikepoint_2026-12-02_0800 (1).json.gz", good)             # a copy must not count twice

    db = duckdb.connect()
    db.execute(build_database.read_sql("01_schema.sql"))
    build_database.load_snapshots(db, tmp_path, batch_size=100)
    assert db.execute("SELECT COUNT(*) FROM station_status").fetchone()[0] == 1
    assert capsys.readouterr().out.count("SKIPPED") == 4

    for minute in ("05", "10", "15", "20"):
        write_snapshot(tmp_path, f"bikepoint_2026-12-02_08{minute}.json.gz", good)
    build_database.load_snapshots(db, tmp_path, batch_size=100)
    assert db.execute("SELECT COUNT(*) FROM station_status").fetchone()[0] == 5


def test_build_says_what_is_wrong_when_there_is_nothing_to_analyse(tmp_path):
    path = str(tmp_path / "bikes.duckdb")
    with pytest.raises(SystemExit, match="No snapshots in"):
        build_database.build(path, str(tmp_path), str(tmp_path), "2026-12-01", "2026-12-31")
    write_snapshot(tmp_path, "bikepoint_2027-01-05_0800.json.gz", [station(1, "001", "A, Soho", 51.5, -0.1, 10, 3, 7)])
    with pytest.raises(SystemExit, match="src/config.py"):
        build_database.build(path, str(tmp_path), str(tmp_path), "2026-12-01", "2026-12-31")


# ---------------------------------------------------------------- The calculation, one week by hand
def summary(status, trips, from_date="2026-12-01", to_date="2026-12-31", metres=1000, docks=10):
    """Two stations. Station 2 always has bikes, but it is 1 km away, which is too far to walk."""
    db = duckdb.connect()
    build_database.set_variables(db, from_date, to_date)
    db.execute(build_database.read_sql("01_schema.sql"))
    db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, -0.1, ?, NULL, 'Test', 'central')",
                   [(1, "001", "A", 51.5, docks), (2, "002", "B", 51.5 + metres / 111195, docks)])
    for time, bikes in status:          # bikes = None: the station is closed and not in the feed
        db.executemany("INSERT INTO station_status VALUES (?, ?, 10, ?, 0, ?)",
                       ([] if bikes is None else [(1, time, bikes, 10 - bikes)]) + [(2, time, 5, 5)])
    db.execute("CREATE TABLE trips (trip_id BIGINT, bike VARCHAR, start_station_id INTEGER, end_station_id INTEGER, "
               "start_time TIMESTAMP, end_time TIMESTAMP, duration_min DOUBLE, bike_type VARCHAR)")
    db.executemany("INSERT INTO trips VALUES (?, '1', 1, 2, ?, ?, 10, 'classic')", [(i, time, time) for i, time in enumerate(trips)])
    db.execute(build_database.read_sql("04_summary.sql"))
    return db


def test_a_normal_week_adds_up():
    # Wednesday: empty at 08:00, bikes at 08:50. Both count 10 minutes (a gap is not guessed): empty half of the time.
    # Saturday: empty all the time.
    status = [("2026-12-02 08:00", 0), ("2026-12-02 08:50", 5), ("2026-12-05 08:00", 0), ("2026-12-05 08:05", 0)]
    # A year earlier: 4 trips on a Wednesday and 2 on a Thursday = 3 per weekday. 1 on a Saturday.
    trips = ["2025-12-03 08:10"] * 4 + ["2025-12-04 08:10"] * 2 + ["2025-12-06 08:10"]
    trips_week, low, likely, high, empty_hours, share = summary(status, trips).execute("""
        SELECT s.trips_week, lost_trips_week_low, s.lost_trips_week, lost_trips_week_high, empty_hours_day, loss_rate
        FROM station_summary s, borough_summary WHERE station_id = 1""").fetchone()
    assert trips_week == pytest.approx(5 * 3 + 2 * 1)
    assert likely == pytest.approx(5 * 0.5 * 3 + 2 * 1 * 1)             # 9.5 of 17
    assert low == high == pytest.approx(likely)                         # nobody walks 1 km
    assert empty_hours == pytest.approx((5 * 0.5 + 2 * 1) / 7)
    assert share == pytest.approx(9.5 / 17)


@pytest.mark.parametrize("metres, likely, low", [(200, 0.388, 0), (400, 0.776, 0.776), (600, 1, 1)])
def test_the_further_away_the_next_bike_is_the_more_give_up(metres, likely, low):
    # One trip a day, always empty. The low answer is that everyone walks, but only up to 300 metres.
    db = summary([("2026-12-02 08:00", 0)], ["2025-12-03 08:10"], metres=metres)
    assert db.execute("SELECT lost_trips, lost_trips_low FROM lost_hour WHERE station_id = 1").fetchone() \
        == pytest.approx((likely, low), abs=0.001)


def test_time_when_a_station_is_closed_counts_as_time_without_loss():
    # Closed on three weekdays of four, and empty on the fourth. One day must not stand for all of them.
    # The Saturday is only there to make every weekday snapshot count for the same ten minutes.
    days = {1: None, 2: None, 3: None, 4: 0, 5: 3}
    db = summary([(f"2026-12-0{day} 08:00", bikes) for day, bikes in days.items()], ["2025-12-03 08:10"])
    assert db.execute("SELECT empty_share, lost_trips FROM lost_hour WHERE station_id = 1").fetchone() == pytest.approx((0.25, 0.25))
    assert db.execute("SELECT turned_away FROM lost_day WHERE station_id = 1").fetchall() == [(1,)]


def test_hours_are_london_time_and_other_dates_are_left_out():
    # In summer 07:00 UTC is 08:00 in London. Two snapshots of 5 minutes, one of them empty. The third is too late.
    status = [("2027-06-02 07:00", 0), ("2027-06-02 07:05", 5), ("2027-07-05 03:00", 0)]
    db = summary(status, ["2025-12-03 08:10"], "2027-06-01", "2027-06-30")
    assert db.execute("SELECT hour, empty_share FROM lost_hour WHERE station_id = 1").fetchall() == [(8, 0.5)]


def test_demand_is_an_average_over_the_days_a_station_was_open():
    # Station 1 has 6 trips on one Wednesday. The day after, a trip only ends at station 2.
    db = summary([("2026-12-02 08:00", 5)], ["2025-12-03 08:10"] * 6)
    db.execute("INSERT INTO trips VALUES (99, '2', NULL, 2, '2025-12-04 08:10', '2025-12-04 08:20', 10, 'classic')")
    db.execute(build_database.read_sql("04_summary.sql"))
    assert db.execute("SELECT trips_out FROM demand_hour WHERE station_id = 1").fetchone()[0] == 6
    assert db.execute("SELECT trips_in FROM demand_hour WHERE station_id = 2").fetchone()[0] == pytest.approx(7 / 2)


def test_bikes_are_enough_on_four_days_out_of_five():
    # 6 trips between 8 and 9. Empty the first 10, 20, 30, 40 and 50 minutes: 1, 2, 3, 4 and 5 customers are turned away.
    # At nine o'clock there are 3, 4, 5, 6 and 7 bikes that nobody uses for the rest of the day.
    status = [(f"2026-12-{6 + day:02d} 08:{minute:02d}", 0 if minute < 10 * day else 9) for day in range(1, 6) for minute in range(0, 60, 5)]
    status += [(f"2026-12-{6 + day:02d} 09:00", 2 + day) for day in range(1, 6)]
    db = summary(status, ["2025-12-03 08:10"] * 6)
    assert db.execute("SELECT bikes_to_bring FROM refill_list WHERE station_id = 1").fetchone()[0] == 4
    assert db.execute("SELECT bikes FROM spare_bikes WHERE station_id = 1 AND hour = 9").fetchone()[0] == 3


def test_never_more_bikes_than_a_van_can_carry():
    status = [(f"2026-12-0{day} 08:{minute:02d}", 0) for day in (1, 2, 3) for minute in range(0, 60, 5)]
    db = summary(status, ["2025-12-03 08:10"] * 30, docks=40)
    assert db.execute("SELECT lost_trips, bikes_to_bring FROM refill_list").fetchall() == [(pytest.approx(30), 20)]


def test_a_closed_station_has_no_spare_bikes():
    # Closed on one weekday, nine unused bikes on three: a van cannot count on them on four days out of five.
    days = {1: None, 2: 9, 3: 9, 4: 9}
    db = summary([(f"2026-12-0{day} 08:00", bikes) for day, bikes in days.items()], ["2025-12-03 08:10"])
    assert db.execute("SELECT station_id, bikes FROM spare_bikes ORDER BY 1").fetchall() == [(1, 0), (2, 5)]


def test_station_that_disappears_is_left_out():
    db = summary([("2026-12-02 08:00", 5), ("2026-12-02 08:05", 5)], ["2025-12-03 08:10"])
    db.execute("INSERT INTO stations VALUES (3, '003', 'C', 51.52, -0.1, 10, NULL, 'Test', 'central')")
    db.execute("INSERT INTO station_status VALUES (3, '2026-12-02 08:00', 10, 0, 0, 10)")       # gone five minutes later
    db.execute(build_database.read_sql("04_summary.sql"))
    assert db.execute("SELECT station_id FROM station_summary ORDER BY 1").fetchall() == [(1,), (2,)]


def test_worst_three_hours_in_a_row():
    # Empty all morning. Trips: 1 at 6, 1 at 7, 5 at 8, 1 at 9 and 4 at 10. The worst three hours are 8 to 11.
    status = [(f"2026-12-0{day} {hour:02d}:{minute:02d}", 0) for day in (1, 2, 3) for hour in range(6, 12) for minute in range(0, 60, 5)]
    trips = [f"2025-12-03 {hour:02d}:10" for hour in (6, 7, 8, 8, 8, 8, 8, 9, 10, 10, 10, 10)]
    assert summary(status, trips).execute("SELECT from_hour, to_hour, lost_trips, bikes_to_bring FROM refill_list").fetchall() \
        == [(8, 11, pytest.approx(10), 10)]
