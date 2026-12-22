"""Does the refill plan work on days it has not seen?

    python src/check_plan.py

A plan always looks good on the days it was made from. So one week at a time is hidden: the plan is made
from the other weeks and then driven on the hidden days, with the bikes that were really at the stations.

  * a van can only pick up bikes that were there, and only leave as many as there are free docks
  * a refill only counts on days when customers really were turned away
  * trips that may be lost where the bikes were taken are subtracted

The result is saved in the table plan_test. It needs the full database, with every snapshot.
"""
import sys

import duckdb
import numpy as np

import config
import refill_plan
from refill_plan import EFFECT_MINUTES, RESERVE, STEP

SLOTS = 24 * 60 // STEP


def hide_week(db, week):
    """Make tables without the hidden week. The planner only reads these."""
    db.execute("CREATE OR REPLACE TEMP TABLE seen_days AS SELECT * FROM days WHERE week(day) <> ?", [week])
    db.execute("CREATE OR REPLACE TEMP TABLE seen_lost_day AS SELECT * FROM lost_day WHERE week(day) <> ?", [week])
    db.execute("""
        CREATE OR REPLACE TEMP TABLE seen_spare_bikes AS
        WITH unused AS (
            SELECT station_id, day_type, hour, MIN(lowest_bikes) OVER (PARTITION BY station_id, day ORDER BY hour
                ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) AS bikes
            FROM availability_day WHERE week(day) <> ?
        )
        SELECT station_id, day_type, hour, quantile_disc(bikes, 0.2) AS bikes FROM unused GROUP BY ALL""", [week])


def load_day(db, day, station_row):
    """What really happened that day: bikes and free docks every fifth minute, trips lost every hour."""
    status = np.zeros((2, len(station_row), SLOTS), int) - 1
    for station_id, slot, bikes, free_docks in db.execute(f"""
            SELECT station_id, (hour(ts_london) * 60 + minute(ts_london)) // {STEP}, bikes, empty_docks
            FROM station_status JOIN snapshots USING (ts_utc) JOIN station_summary USING (station_id)
            WHERE ts_london::DATE = ? ORDER BY ts_utc""", [day]).fetchall():
        status[:, station_row[station_id], slot] = bikes, free_docks
    for slot in range(1, SLOTS):                        # no snapshot: nothing has changed since the last one
        gap = status[:, :, slot] < 0
        status[:, :, slot][gap] = status[:, :, slot - 1][gap]

    trips = np.zeros((2, len(station_row), 24))
    for station_id, hour, away, gave_up in db.execute(
            "SELECT station_id, hour, turned_away, lost_trips FROM lost_day WHERE day = ?", [day]).fetchall():
        trips[:, station_row[station_id], hour] = away, gave_up
    return status, trips


def drive(route, status, trips):
    """Drive one route on one day. Returns trips won back, the same if every customer gives up at an empty station,
    and trips that may be lost where the bikes were taken."""
    (bikes_there, free_docks), (turned_away, lost) = np.maximum(status, 0), trips
    hour_starts, load, won, won_high, lost_at_source = np.arange(24) * 60, 0, 0.0, 0.0, 0.0
    for minute, action, station, bikes, _, _, _ in route:
        slot = int(minute // STEP)
        if action == "pick up":
            taken = min(bikes, max(bikes_there[station, slot] - RESERVE, 0))
            load += taken
            lost_at_source += max(0, taken - bikes_there[station, slot:].min())      # bikes others needed later
        else:
            left = min(bikes, load, free_docks[station, slot])
            load -= left
            overlap = np.minimum(hour_starts + 60, minute + EFFECT_MINUTES) - np.maximum(hour_starts, minute)
            part = np.clip(overlap, 0, 60) / 60
            away = turned_away[station] @ part
            if away > 0:
                won += lost[station] @ part * min(1, left / away)
                won_high += min(away, left)
    return won, won_high, lost_at_source


def check(database):
    db = duckdb.connect(database)
    db.execute("SET memory_limit = '400MB'")            # so it also runs on the small server
    areas = [""] + [r[0] for r in db.execute("SELECT borough FROM borough_summary ORDER BY borough").fetchall()]
    weeks = db.execute("SELECT day_type, week(day), list(day ORDER BY day) FROM days GROUP BY ALL ORDER BY ALL").fetchall()
    station_row = {r[0]: i for i, r in enumerate(db.execute("SELECT station_id FROM station_summary ORDER BY 1").fetchall())}

    results = {}        # (day type, shift, area, van) -> one row per hidden day: promised, won, won_high, lost at the source
    for day_type, week, days in weeks:
        hide_week(db, week)
        shifts = refill_plan.load_shifts(db, day_type, prefix="seen_")
        plans = {(name, area): shift.plan(area) for name, shift in shifts.items() for area in areas}
        for day in days:
            status, trips = load_day(db, day, station_row)
            for (name, area), routes in plans.items():
                for van in range(refill_plan.VANS):
                    row = (0.0, 0.0, 0.0, 0.0)
                    if van < len(routes):
                        row = (sum(stop[6] for stop in routes[van]), *drive(routes[van], status, trips))
                    results.setdefault((day_type, name, area, van + 1), []).append(row)
        print(f"{day_type}s in week {week}: plan made from the other weeks, driven on {len(days)} days")

    db.execute("""CREATE OR REPLACE TABLE plan_test (day_type VARCHAR, shift VARCHAR, area VARCHAR, van INTEGER,
        days INTEGER, promised DOUBLE, won DOUBLE, won_high DOUBLE, lost_at_source DOUBLE)""")
    for key, rows in results.items():
        averages = [round(float(x), 2) for x in np.mean(rows, axis=0)]
        db.execute("INSERT INTO plan_test VALUES (?,?,?,?,?,?,?,?,?)", [*key, len(rows), *averages])

    print(f"\n{'All of London, two vans':28}{'promised':>10}{'won back':>10}{'if all give up':>16}{'lost at source':>16}   (trips per day)")
    for row in db.execute("""SELECT day_type || ' ' || shift, SUM(promised), SUM(won), SUM(won_high), SUM(lost_at_source)
                             FROM plan_test WHERE area = '' AND van <= 2 GROUP BY 1 ORDER BY 1""").fetchall():
        print(f"{row[0]:28}{row[1]:10.1f}{row[2]:10.1f}{row[3]:16.1f}{row[4]:16.1f}")
    db.close()


if __name__ == "__main__":
    check(config.find_database(sys.argv[1:2] or [config.DATABASE]))
