"""Do customers go on to the next station? A tiny London where the answer is known in advance."""
import build_database
import check_giving_up
import duckdb
import pytest
from check_giving_up import AFTER, BEFORE, share


def london(far_away_is_busy=False, twin=False, busy_area=False):
    """24 customers normally come to A between 8 and 9: two every five minutes. A has bikes on seven normal weekdays, but on
    Wednesday 2 December it is empty from 8:30. One bike normally leaves B, 200 metres away, every five minutes. When A is
    empty it is two: half of A's customers went on to B. C is 900 metres away, too far to walk to.
    On Thursday A loses bikes just as fast but does not run out. In a busy area B lends out one more bike then too.
    A twin is a copy of A at the same address."""
    db = duckdb.connect()
    build_database.set_variables(db, "2026-12-01", "2026-12-31")
    db.execute(build_database.read_sql("01_schema.sql"))
    stations = [(1, "001", "A", 51.5), (2, "002", "B", 51.5 + 200 / 111195), (3, "003", "C", 51.5 - 900 / 111195)]
    trips = "SELECT i AS trip_id, i AS bike, {} AS start_station_id, 2 AS end_station_id, TIMESTAMP '2025-12-03 08:10' AS start_time, " \
            "TIMESTAMP '2025-12-03 08:20' AS end_time FROM range(24) t(i)"
    db.execute("CREATE TABLE trips AS " + " UNION ALL ".join(trips.format(a) for a in ((1, 4) if twin else (1,))))
    if twin:
        stations.append((4, "004", "Twin", 51.5))
    db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, -0.1, 40, NULL, 'Test', 'central')", stations)
    for step in range(12):
        since_empty = max(0, step - 6)
        fast = min(6, max(0, 2 * (step - 3)))       # A loses six bikes between 8:15 and 8:30
        normal = [(day, 20, 39 - step, 39) for day in (4, 7, 8, 9, 10, 11)]
        for day, a, b, c in [(2, 6 - fast, 39 - step - since_empty, 39 - since_empty * far_away_is_busy),
                             (3, 20 - fast, 39 - step - since_empty * busy_area, 39)] + normal:
            db.executemany("INSERT INTO station_status VALUES (?, ?, 40, ?, 0, 40)",
                           [(station, f"2026-12-{day:02d} 08:{5 * step:02d}", bikes) for station, bikes in ((1, a), (2, b), (3, c), (4, a))])
    db.execute(build_database.read_sql("04_summary.sql").split("-- 14. DAILY TRIPS")[0])
    check_giving_up.prepare(db)
    return db


def test_share_who_went_on():
    db = london()
    assert share(db, "nearest") == pytest.approx(0.5)
    assert share(db) == pytest.approx(0.5)
    assert share(db, demand=0.5) == pytest.approx(1)        # with half as many customers, everyone went on


def test_it_starts_when_the_station_becomes_empty():
    db = london()
    assert share(db, when=BEFORE) == pytest.approx(0)
    assert share(db, when=AFTER) == pytest.approx(0.5)


def test_a_busy_day_everywhere_does_not_count_as_going_on():
    # C also lends out one more bike every five minutes, so the extra bikes from B prove nothing.
    db = london(far_away_is_busy=True)
    assert share(db, "around") == pytest.approx(0.5)
    assert share(db) == pytest.approx(0, abs=0.05)


def test_a_station_that_is_just_as_busy_but_does_not_run_out():
    as_busy = {"when": "TRUE", "table": "as_busy"}
    assert share(london(), **as_busy) == pytest.approx(0)
    assert share(london(busy_area=True), **as_busy) == pytest.approx(0.5, abs=0.1)


def test_two_empty_stations_at_the_same_time_are_left_out():
    # Nobody knows which of them the extra customers came from.
    assert london(twin=True).execute("SELECT COUNT(*) FROM moments WHERE minutes > 0").fetchone()[0] == 0


@pytest.mark.parametrize("nearest, around, stays", [(0.3, 0.6, True), (0.36, 0.2, True), (0.6, 0.64, True), (0.34, 0.2, False), (0.66, 0.9, False)])
def test_the_rule_that_was_decided_in_advance(nearest, around, stays):
    assert check_giving_up.paris_rate_stays(0.5, nearest, around) == stays
