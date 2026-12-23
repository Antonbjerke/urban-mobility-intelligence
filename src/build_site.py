"""Write the data files for the interactive page in docs/ (GitHub Pages).

    python src/build_site.py
    python -m http.server -d docs      then open http://localhost:8000

The page itself is plain HTML and JavaScript. It has no server and no database,
so everything it shows has to be written to small JSON files first.
"""
import json
import os
import sys

import duckdb

import config
from ask import run_sql
from van_stops import ENOUGH

OUT = "docs/data"
SHORT_NAMES = {"Kensington and Chelsea": "Kensington", "Hammersmith and Fulham": "Hammersmith", "City of London": "City"}


def hours(column, decimals):
    """24 values in one text: '0,0.5,1.2,...'. Much smaller than 24 rows."""
    return f"array_to_string(list(CAST(round({column}, {decimals}) AS VARCHAR) ORDER BY hour), ',')"


QUERIES = {
    "totals": """
        SELECT round(SUM(lost_trips_week_low)) AS low, round(SUM(lost_trips_week)) AS lost, round(SUM(lost_trips_week_high)) AS high,
               round(SUM(lost_gbp_week)) AS gbp, round(SUM(trips_week)) AS trips, COUNT(*) AS stations,
               (SELECT CAST(from_date AS VARCHAR) FROM build_info) AS first_day, (SELECT CAST(to_date AS VARCHAR) FROM build_info) AS last_day
        FROM station_summary""",
    "stations": """
        WITH e AS (SELECT station_id, SUM(ebike_trips) / SUM(trips) AS ebike_share FROM trips_day GROUP BY station_id)
        SELECT s.station_id, name, borough, zone, round(lat, 5) AS lat, round(lon, 5) AS lon, docks,
               round(trips_week, 1) AS trips_week, round(lost_trips_week, 2) AS lost, round(lost_trips_week_low, 2) AS lost_low,
               round(lost_trips_week_high, 2) AS lost_high, round(empty_hours_day, 2) AS empty_hours_day,
               round(full_hours_day, 2) AS full_hours_day, worst_day_type, worst_hour, loss_rank,
               round(COALESCE(e.ebike_share, 0), 3) AS ebike_share,
               round(m.taken_away, 1) AS taken_away, round(m.brought_in, 1) AS brought_in
        FROM station_summary s LEFT JOIN e USING (station_id) LEFT JOIN moved_bikes m USING (station_id)
        ORDER BY loss_rank, station_id""",
    "boroughs": """
        SELECT borough, stations, round(trips_week) AS trips_week, round(lost_trips_week, 1) AS lost,
               round(avg_lost_per_station, 2) AS avg_lost, round(median_lost_per_station, 2) AS median_lost,
               worst_station, round(loss_rate, 4) AS loss_rate
        FROM borough_summary ORDER BY lost_trips_week DESC""",
    "zones": """
        SELECT zone, day_type, hour, round(empty_share, 4) AS empty_share, round(lost_trips, 2) AS lost
        FROM zone_hour ORDER BY ALL""",
    "refill": """
        SELECT day_type || '-' || station_id AS id, day_type, station_id, name, borough, from_hour,
               round(lost_trips, 2) AS lost, bikes_to_bring AS bikes
        FROM refill_list WHERE lost_trips >= 0.5 ORDER BY day_type, priority""",
    "profiles": f"""
        SELECT station_id, day_type, {hours('100 * empty_share', 1)} AS empty_pct, {hours('100 * full_share', 1)} AS full_pct,
               {hours('trips_out', 2)} AS trips, {hours('trips_in', 2)} AS returned, {hours('lost_trips', 3)} AS lost
        FROM lost_hour WHERE station_id IN (SELECT station_id FROM station_summary) GROUP BY ALL ORDER BY ALL""",
    "days": """
        SELECT station_id, CAST(day AS VARCHAR) AS day, trips, ebike_trips FROM trips_day
        WHERE station_id IN (SELECT station_id FROM station_summary) ORDER BY ALL""",
    "plan": """
        SELECT concat_ws('-', day_type, shift, area, van, stop) AS id, day_type, shift, area, van, stop, minute, action,
               station_id, name, bikes, on_board, km, trips_won
        FROM refill_plan ORDER BY day_type, shift, area, van, stop""",
    "plan_test": """
        SELECT day_type, shift, area, van, days, promised, won, lost_at_source
        FROM plan_test WHERE promised > 0 ORDER BY day_type, shift, area, van""",
    "vans_today": f"""
        SELECT v.day_type, COUNT(*) / d.n AS stops, round(SUM(v.bikes) / d.n) AS bikes, round(SUM(needed) / SUM(v.bikes), 4) AS needed,
               round(COUNT(*) FILTER (bikes_before >= {ENOUGH}) / COUNT(*), 4) AS enough, d.n AS days
        FROM van_stops v JOIN (SELECT day_type, COUNT(*) AS n FROM days GROUP BY day_type) d USING (day_type)
        WHERE action = 'drop off' GROUP BY v.day_type, d.n ORDER BY v.day_type""",
    "van_test": """
        SELECT rule, day_type, round(ANY_VALUE(stops), 2) AS stops, round(ANY_VALUE(moved), 2) AS moved,
               round(MIN(trips), 2) AS least, round(MAX(trips), 2) AS most
        FROM van_test GROUP BY rule, day_type ORDER BY rule, day_type""",
    "van_habits": """
        SELECT v.day_type || '-' || v.station_id AS id, v.day_type, v.station_id, s.name, COUNT(*) AS stops,
               SUM(v.bikes) AS bikes, SUM(v.bikes - needed) AS not_needed
        FROM van_stops v JOIN station_summary s USING (station_id)
        WHERE action = 'drop off' GROUP BY v.day_type, v.station_id, s.name
        HAVING stops >= 3 AND not_needed >= 10 ORDER BY v.day_type, not_needed DESC, s.name""",
    "forecast_test": "SELECT test, name, round(value, 4) AS value FROM forecast_test ORDER BY ALL",
}


QUESTIONS = {
    "Which stations in Camden lose the most trips?": """SELECT name, round(lost_trips_week) AS lost_trips_a_week, worst_hour
FROM station_summary
WHERE borough = 'Camden'
ORDER BY lost_trips_week DESC
LIMIT 5""",
    "Where do we need bikes before the weekday morning rush?": """SELECT name, borough, from_hour, bikes_to_bring
FROM refill_list
WHERE day_type = 'weekday' AND from_hour BETWEEN 5 AND 9
ORDER BY priority
LIMIT 5""",
    "Are e-bikes more popular at weekends?": """SELECT CASE WHEN isodow(day) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type,
       round(100.0 * SUM(ebike_trips) / SUM(trips), 1) AS ebike_percent
FROM trips_day
GROUP BY day_type
ORDER BY day_type""",
    "Which boroughs lose the largest share of their trips?": """SELECT borough, round(100 * loss_rate, 1) AS lost_percent,
       round(lost_trips_week) AS lost_trips_a_week
FROM borough_summary
ORDER BY loss_rate DESC
LIMIT 5""",
}


def example_questions(database):
    """Prepared examples, run through the same safety checks as the live assistant."""
    result = []
    for question, sql in QUESTIONS.items():
        table = run_sql(sql, database)
        result.append({"question": question, "sql": sql, "columns": json.dumps(list(table.columns)),
                       "result": table.to_json(orient="records")})
    return result


def rows(db, sql):
    cursor = db.execute(sql)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def borders(db):
    """Borough outlines near the stations, with fewer points so the file stays small."""
    centre = {r["borough"]: r for r in rows(db, "SELECT borough, AVG(lon) AS lx, AVG(lat) AS ly FROM station_summary GROUP BY borough")}
    result = []
    for feature in json.load(open(config.BOROUGH_FILE))["features"]:
        name, geometry = feature["properties"]["name"], feature["geometry"]
        polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        for number, polygon in enumerate(polygons):
            ring = [polygon[0][0]]
            for point in polygon[0][1:]:
                if abs(point[0] - ring[-1][0]) + abs(point[1] - ring[-1][1]) > 0.0007:
                    ring.append(point)
            ring.append(polygon[0][0])
            if sum((b[0] - a[0]) * (b[1] + a[1]) for a, b in zip(ring, ring[1:])) < 0:
                ring.reverse()          # the map library wants clockwise outlines
            lon, lat = [p[0] for p in ring], [p[1] for p in ring]
            if max(lon) < -0.26 or min(lon) > 0.03 or max(lat) < 51.44 or min(lat) > 51.56:
                continue
            label = centre.get(name) if number == 0 else None
            result.append({"borough": name, "label": SHORT_NAMES.get(name, name) if label else "",
                           "lx": round(label["lx"], 4) if label else None, "ly": round(label["ly"], 4) if label else None,
                           "rings": json.dumps([[[round(x, 4), round(y, 4)] for x, y in ring]], separators=(",", ":"))})
    return result


def build(database, out=OUT):
    db = duckdb.connect(database, read_only=True)
    if out == OUT and db.execute("SELECT is_demo FROM build_info").fetchone()[0]:
        raise SystemExit("This is demo data, and the page should only show real data. "
                         "Its data files are already in docs/data, so there is nothing to build.")
    os.makedirs(out, exist_ok=True)
    data = {name: rows(db, sql) for name, sql in QUERIES.items()}
    data["borders"] = borders(db)
    db.close()
    data["asked"] = example_questions(database)
    # Convert everything first: if one table is wrong, no file is touched.
    texts = {name: json.dumps(table, separators=(",", ":"), default=str, allow_nan=False) for name, table in data.items()}
    for name, text in texts.items():
        with open(f"{out}/{name}.json", "w") as file:
            file.write(text)
        print(f"{name:10} {len(data[name]):>7,} rows  {len(text) / 1000:>6.0f} kB")


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else config.find_database())
