"""Do customers go on to the next station? A tiny London where the answer is known in advance."""
import build_database
import check_giving_up
import duckdb
import pytest


def london(far_away_is_busy):
    """24 customers normally come to A between 8 and 9: two every five minutes. A is empty on Wednesday but not on Thursday.
    One bike normally leaves B, 200 metres away, every five minutes. On Wednesday two: half of A's customers went on to B.
    C is 900 metres away, too far to walk to."""
    db = duckdb.connect()
    build_database.set_variables(db, "2026-12-01", "2026-12-31")
    db.execute(build_database.read_sql("01_schema.sql"))
    db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, -0.1, 30, NULL, 'Test', 'central')",
                   [(1, "001", "A", 51.5), (2, "002", "B", 51.5 + 200 / 111195), (3, "003", "C", 51.5 - 900 / 111195)])
    for step in range(12):
        for day, bikes in ((2, (0, 28 - 2 * step, 28 - step * far_away_is_busy)), (3, (10, 28 - step, 28))):
            db.executemany("INSERT INTO station_status VALUES (?, ?, 30, ?, 0, ?)",
                           [(station, f"2026-12-0{day} 08:{5 * step:02d}", number, 30) for station, number in enumerate(bikes, 1)])
    db.execute("CREATE TABLE trips AS SELECT i AS trip_id, i AS bike, 1 AS start_station_id, 2 AS end_station_id, "
               "TIMESTAMP '2025-12-03 08:10' AS start_time, TIMESTAMP '2025-12-03 08:20' AS end_time FROM range(24) t(i)")
    db.execute(build_database.read_sql("04_summary.sql").split("-- 14. DAILY TRIPS")[0])
    check_giving_up.prepare(db)
    return db


def test_share_who_went_on():
    db = london(far_away_is_busy=False)
    assert check_giving_up.share_who_went_on(db) == pytest.approx(0.5)
    assert check_giving_up.share_who_went_on(db, demand=0.5) == pytest.approx(1)        # with half as many customers, everyone went on
    assert check_giving_up.went_on_around(db) == pytest.approx(0.5)


def test_a_busy_day_everywhere_does_not_count_as_going_on():
    # C also lends out one more bike every five minutes, so the extra bikes from B prove nothing.
    assert check_giving_up.went_on_around(london(far_away_is_busy=True)) == pytest.approx(0)


@pytest.mark.parametrize("nearest, around, stays", [(0.3, 0.6, True), (0.36, 0.2, True), (0.6, 0.64, True), (0.34, 0.2, False), (0.66, 0.9, False)])
def test_the_rule_that_was_decided_in_advance(nearest, around, stays):
    assert check_giving_up.paris_rate_stays(0.5, nearest, around) == stays
