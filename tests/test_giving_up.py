"""Do customers go on to the next station? Two stations 200 metres apart, with an answer known in advance."""
import build_database
import check_giving_up
import duckdb
import pytest


def test_share_who_went_on():
    # 24 customers normally come to A between 8 and 9: two every five minutes. A is empty on Wednesday but not on Thursday.
    # One bike normally leaves B every five minutes, on Wednesday two: half of A's customers went on to B.
    db = duckdb.connect()
    build_database.set_variables(db, "2026-12-01", "2026-12-31")
    db.execute(build_database.read_sql("01_schema.sql"))
    db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, -0.1, 30, NULL, 'Test', 'central')",
                   [(1, "001", "A", 51.5), (2, "002", "B", 51.5 + 200 / 111195)])
    for minute in range(0, 60, 5):
        for day, bikes_a, bikes_b in ((2, 0, 28 - 2 * minute // 5), (3, 10, 28 - minute // 5)):
            time = f"2026-12-0{day} 08:{minute:02d}"
            db.executemany("INSERT INTO station_status VALUES (?, ?, 30, ?, 0, ?)", [(1, time, bikes_a, 30), (2, time, bikes_b, 10)])
    db.execute("CREATE TABLE trips AS SELECT i AS trip_id, i AS bike, 1 AS start_station_id, 2 AS end_station_id, "
               "TIMESTAMP '2025-12-03 08:10' AS start_time, TIMESTAMP '2025-12-03 08:20' AS end_time FROM range(24) t(i)")
    db.execute(build_database.read_sql("04_summary.sql").split("-- 14. DAILY TRIPS")[0])

    check_giving_up.prepare(db)
    assert check_giving_up.share_who_went_on(db) == pytest.approx(0.5)
    assert check_giving_up.share_who_went_on(db, demand=0.5) == pytest.approx(1)        # with half as many customers, everyone went on
