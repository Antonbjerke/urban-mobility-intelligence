"""Check the collected data before trusting the results.

    python src/check_data.py

Prints what a person should look at: gaps in the collection, stations that look
closed rather than empty, and the main results.
"""
import sys

import duckdb
import numpy as np

import config


def show(db, title, sql):
    result = db.execute(sql)
    names = [column[0] for column in result.description]
    rows = [[f"{v:,.2f}" if isinstance(v, float) else str(v)[:38] for v in row] for row in result.fetchall()]
    widths = [max(len(row[i]) for row in [names] + rows) for i in range(len(names))]
    print(f"\n## {title}")
    for row in [names] + rows:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)))


def other_days(db, draws=5000):
    """How much depends on which days happened to be in the period? Draw as many days at random, thousands of times."""
    random = np.random.default_rng(1)
    lost = {}
    for day_type in ("weekday", "weekend"):         # one row per station, one column per day
        cells = db.execute("""
            SELECT station_id, day, SUM(COALESCE(lost_trips, 0)) AS lost
            FROM station_summary CROSS JOIN (SELECT day FROM days WHERE day_type = ?) LEFT JOIN lost_day USING (station_id, day)
            GROUP BY ALL ORDER BY station_id, day""", [day_type]).fetchnumpy()["lost"]
        lost[day_type] = np.asarray(cells, float).reshape(db.execute("SELECT COUNT(*) FROM station_summary").fetchone()[0], -1)

    def week(pick):
        return sum(days * table[:, pick(table.shape[1])].mean(axis=1)
                   for days, table in ((5, lost["weekday"]), (2, lost["weekend"])) if table.shape[1])

    real = week(np.arange)
    drawn = np.array([week(lambda n: random.integers(0, n, n)) for _ in range(draws)])
    low, high = np.quantile(drawn.sum(axis=1), [0.025, 0.975])
    worst = set(np.argsort(-real)[:20])
    stay = np.mean([len(worst & set(np.argsort(-one)[:20])) for one in drawn])
    print("\n## If other days from the same weeks had been collected")
    print(f"Lost trips per week: {low:,.0f} to {high:,.0f} in 95% of {draws:,} random draws")
    print(f"The worst station stays first in {np.mean(drawn.argmax(axis=1) == real.argmax()):.0%} of the draws, "
          f"and {stay:.0f} of the 20 worst stay among the 20 worst")


def check(database):
    db = duckdb.connect(database, read_only=True)

    show(db, "Collection", """
        SELECT COUNT(*) AS snapshots, MIN(ts_london)::VARCHAR AS first, MAX(ts_london)::VARCHAR AS last,
               round(SUM(minutes) / 60, 1) AS hours,
               round(100 * SUM(minutes) / ANY_VALUE((to_date - from_date + 1) * 1440), 1) AS pct_covered
        FROM snapshots, build_info""")

    show(db, "Days with less than 95% coverage, also days without any snapshot", """
        SELECT d::DATE::VARCHAR AS day, COUNT(ts_utc) AS snapshots, round(COALESCE(SUM(minutes), 0) / 60, 1) AS hours
        FROM build_info, generate_series(from_date, to_date, INTERVAL 1 DAY) AS calendar(d)
        LEFT JOIN snapshots ON ts_london::DATE = d::DATE
        GROUP BY d HAVING COALESCE(SUM(minutes), 0) < 0.95 * 1440 ORDER BY 1""")

    show(db, "Average per snapshot", """
        SELECT round(COUNT(*) / COUNT(DISTINCT ts_utc), 1) AS stations,
               round(SUM(bikes) / COUNT(DISTINCT ts_utc), 0) AS bikes,
               round(COUNT(*) FILTER (state = 'EMPTY') / COUNT(DISTINCT ts_utc), 1) AS empty,
               round(COUNT(*) FILTER (state = 'FULL') / COUNT(DISTINCT ts_utc), 1) AS full_,
               round(COUNT(*) FILTER (state = 'OUT_OF_SERVICE') / COUNT(DISTINCT ts_utc), 1) AS out_of_service
        FROM station_state""")

    show(db, "Empty more than 12 hours a day: closed, not empty?", """
        SELECT name, borough, round(empty_hours_day, 1) AS empty_h, round(trips_week, 0) AS trips_week,
               round(lost_trips_week, 0) AS lost_trips
        FROM station_summary WHERE empty_hours_day > 12 ORDER BY lost_trips DESC LIMIT 12""")

    show(db, "Stations that disappeared during the period (left out)", """
        SELECT name, last_seen::VARCHAR AS last_seen FROM stations
        WHERE station_id NOT IN (SELECT station_id FROM open_stations) ORDER BY last_seen""")

    show(db, "Stations that were closed for part of the period (counted as time without loss)", """
        SELECT s.name, round(100 * SUM(t.minutes) / (SELECT SUM(minutes) FROM snapshots), 0) AS pct_open,
               round(ANY_VALUE(s.lost_trips_week), 0) AS lost_trips
        FROM station_state t JOIN station_summary s USING (station_id)
        GROUP BY s.name HAVING pct_open < 97 ORDER BY pct_open""")

    show(db, "Stations with journeys on fewer than 10 days last year: the loss is unknown or uncertain", """
        SELECT name, borough, round(empty_hours_day, 1) AS empty_h, COUNT(day) AS days_with_journeys
        FROM station_summary LEFT JOIN trips_day USING (station_id)
        GROUP BY ALL HAVING COUNT(day) < 10 ORDER BY days_with_journeys, name""")

    show(db, "Longest time without any change at an empty station (hours)", """
        WITH marked AS (
            SELECT station_id, ts_utc, minutes, state,
                   SUM(CASE WHEN state <> 'EMPTY' THEN 1 ELSE 0 END)
                       OVER (PARTITION BY station_id ORDER BY ts_utc) AS streak
            FROM station_state
        ),
        streaks AS (
            SELECT station_id, SUM(minutes) / 60 AS hours, MIN(ts_utc) AS from_utc
            FROM marked WHERE state = 'EMPTY' GROUP BY station_id, streak
        )
        SELECT s.name, round(MAX(hours), 1) AS longest, arg_max(from_utc, hours)::VARCHAR AS from_utc,
               round(ANY_VALUE(s.lost_trips_week), 0) AS lost_trips
        FROM streaks JOIN station_summary s USING (station_id)
        GROUP BY s.name ORDER BY longest DESC LIMIT 12""")

    show(db, "Result per week", """
        SELECT round(SUM(lost_trips_week_low), 0) AS low, round(SUM(lost_trips_week), 0) AS likely,
               round(SUM(lost_trips_week_high), 0) AS high, round(SUM(lost_gbp_week), 0) AS likely_gbp,
               round(SUM(trips_week), 0) AS trips, round(SUM(blocked_returns_week), 0) AS blocked_returns,
               round(100 * SUM(lost_trips_week) FILTER (loss_rank <= 20) / SUM(lost_trips_week), 1) AS top20_pct
        FROM station_summary""")

    show(db, "Lost trips on every single day (is one odd day behind the result?)", """
        SELECT day::VARCHAR AS day, day_type, round(SUM(lost_trips), 0) AS lost_trips, round(SUM(turned_away), 0) AS turned_away
        FROM lost_day GROUP BY day, day_type ORDER BY day""")

    other_days(db)

    show(db, "Service between 07:00 and 21:00 (percent of the time)", """
        SELECT round(100 * SUM((1 - empty_share) * days_per_week) / SUM(days_per_week), 1) AS had_a_bike,
               round(100 * SUM((1 - full_share) * days_per_week) / SUM(days_per_week), 1) AS had_a_free_dock
        FROM lost_hour WHERE hour BETWEEN 7 AND 20""")

    show(db, "Stations that lose the most", """
        SELECT loss_rank AS rank, name, round(lost_trips_week, 0) AS likely, round(lost_trips_week_low, 0) AS low,
               round(lost_trips_week_high, 0) AS high, round(empty_hours_day, 1) AS empty_h, round(trips_week, 0) AS trips,
               worst_day_type AS day, worst_hour AS hour, COUNT(DISTINCT l.day) AS days_empty
        FROM station_summary s LEFT JOIN lost_day l USING (station_id) GROUP BY ALL ORDER BY loss_rank LIMIT 12""")

    show(db, "Boroughs", """
        SELECT borough, stations, round(lost_trips_week, 0) AS lost_trips, round(100 * loss_rate, 1) AS pct_of_trips
        FROM borough_summary ORDER BY lost_trips_week DESC""")

    show(db, "Bikes that TfL's own vans already move on a weekday (2025)", """
        SELECT round(SUM(taken_away), 0) AS bikes FROM moved_bikes""")
    db.close()


if __name__ == "__main__":
    check(config.find_database(sys.argv[1:2] or [config.DATABASE]))
