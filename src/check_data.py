"""Check the collected data before trusting the results.

    python src/check_data.py

Prints what a person should look at: gaps in the collection, stations that look
closed rather than empty, and the main results.
"""
import sys

import duckdb

import config


def show(db, title, sql):
    result = db.execute(sql)
    names = [column[0] for column in result.description]
    rows = [[f"{v:,.2f}" if isinstance(v, float) else str(v)[:38] for v in row] for row in result.fetchall()]
    widths = [max(len(row[i]) for row in [names] + rows) for i in range(len(names))]
    print(f"\n## {title}")
    for row in [names] + rows:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)))


def check(database):
    db = duckdb.connect(database, read_only=True)

    show(db, "Collection", """
        SELECT COUNT(*) AS snapshots, MIN(ts_london)::VARCHAR AS first, MAX(ts_london)::VARCHAR AS last,
               round(SUM(minutes) / 60, 1) AS hours,
               round(100 * SUM(minutes) / (COUNT(DISTINCT ts_london::DATE) * 1440), 1) AS pct_covered
        FROM snapshots""")

    show(db, "Days with less than 95% coverage", """
        SELECT ts_london::DATE::VARCHAR AS day, COUNT(*) AS snapshots, round(SUM(minutes) / 60, 1) AS hours
        FROM snapshots GROUP BY ts_london::DATE HAVING SUM(minutes) < 0.95 * 1440 ORDER BY 1""")

    show(db, "Average per snapshot", """
        SELECT round(COUNT(*) / COUNT(DISTINCT ts_utc), 1) AS stations,
               round(SUM(bikes) / COUNT(DISTINCT ts_utc), 0) AS bikes,
               round(COUNT(*) FILTER (state = 'EMPTY') / COUNT(DISTINCT ts_utc), 1) AS empty,
               round(COUNT(*) FILTER (state = 'FULL') / COUNT(DISTINCT ts_utc), 1) AS full_,
               round(COUNT(*) FILTER (state = 'OUT_OF_SERVICE') / COUNT(DISTINCT ts_utc), 1) AS out_of_service
        FROM station_state""")

    show(db, "Empty more than 12 hours a day: closed, not empty?", """
        SELECT name, borough, round(empty_hours_day, 1) AS empty_h, round(trips_week, 0) AS trips_week,
               round(lost_gbp_week, 0) AS lost_gbp
        FROM station_summary WHERE empty_hours_day > 12 ORDER BY lost_gbp DESC LIMIT 12""")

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
               round(ANY_VALUE(s.lost_gbp_week), 0) AS lost_gbp
        FROM streaks JOIN station_summary s USING (station_id)
        GROUP BY s.name ORDER BY longest DESC LIMIT 12""")

    show(db, "Result per week", """
        SELECT round(SUM(lost_gbp_week_min), 0) AS low_gbp, round(SUM(lost_gbp_week), 0) AS high_gbp,
               round(SUM(lost_trips_week), 0) AS lost_trips, round(SUM(blocked_returns_week), 0) AS blocked,
               round(SUM(revenue_week), 0) AS revenue,
               round(100 * SUM(lost_gbp_week) FILTER (loss_rank <= 20) / SUM(lost_gbp_week), 1) AS top20_pct
        FROM station_summary""")

    show(db, "Stations that lose the most", """
        SELECT loss_rank AS rank, name, round(lost_gbp_week, 0) AS high, round(lost_gbp_week_min, 0) AS low,
               round(empty_hours_day, 1) AS empty_h, round(trips_week, 0) AS trips, worst_day_type AS day, worst_hour AS hour
        FROM station_summary ORDER BY loss_rank LIMIT 12""")

    show(db, "Boroughs", """
        SELECT borough, stations, round(lost_gbp_week, 0) AS lost_gbp, round(100 * loss_rate, 1) AS pct_of_revenue
        FROM borough_summary ORDER BY lost_gbp_week DESC""")
    db.close()


if __name__ == "__main__":
    check(sys.argv[1] if len(sys.argv) > 1 else config.DATABASE)
