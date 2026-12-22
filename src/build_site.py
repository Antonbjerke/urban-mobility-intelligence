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

OUT = "docs/data"
SHORT_NAMES = {"Kensington and Chelsea": "Kensington", "Hammersmith and Fulham": "Hammersmith", "City of London": "City"}


def hours(column, decimals):
    """24 values in one text: '0,0.5,1.2,...'. Much smaller than 24 rows."""
    return f"array_to_string(list(CAST(round({column}, {decimals}) AS VARCHAR) ORDER BY hour), ',')"


QUERIES = {
    "totals": """
        SELECT round(SUM(lost_gbp_week_min), 2) AS lost_low, round(SUM(lost_gbp_week), 2) AS lost_high, COUNT(*) AS stations
        FROM station_summary""",
    "stations": """
        WITH e AS (SELECT station_id, SUM(ebike_trips) / SUM(trips) AS ebike_share FROM trips_day GROUP BY station_id)
        SELECT s.station_id, name, borough, zone, round(lat, 5) AS lat, round(lon, 5) AS lon, docks,
               round(trips_week, 1) AS trips_week, round(revenue_week, 2) AS revenue_week,
               round(lost_trips_week, 2) AS lost_trips_week, round(lost_gbp_week, 2) AS lost_gbp_week,
               round(lost_gbp_week_min, 2) AS lost_gbp_week_min, round(empty_hours_day, 2) AS empty_hours_day,
               round(full_hours_day, 2) AS full_hours_day, worst_day_type, worst_hour, loss_rank,
               round(COALESCE(e.ebike_share, 0), 3) AS ebike_share
        FROM station_summary s LEFT JOIN e USING (station_id) ORDER BY loss_rank, station_id""",
    "boroughs": """
        SELECT borough, stations, round(revenue_week, 2) AS revenue_week, round(lost_gbp_week, 2) AS lost_gbp_week,
               round(avg_lost_per_station, 2) AS avg_lost_per_station,
               round(median_lost_per_station, 2) AS median_lost_per_station, worst_station, round(loss_rate, 4) AS loss_rate
        FROM borough_summary ORDER BY lost_gbp_week DESC""",
    "zones": "SELECT zone, day_type, hour, round(empty_share, 4) AS empty_share FROM zone_hour ORDER BY ALL",
    "vans": """
        SELECT day_type || '-' || station_id AS id, day_type, station_id, name, borough, from_hour,
               round(lost_trips, 2) AS lost_trips, round(lost_gbp, 2) AS lost_gbp, bikes_to_bring, take_from,
               round(take_from_metres) AS take_from_metres
        FROM van_list ORDER BY day_type, priority""",
    "profiles": f"""
        SELECT station_id, day_type, {hours('100 * empty_share', 1)} AS empty_pct, {hours('100 * full_share', 1)} AS full_pct,
               {hours('trips_out', 2)} AS trips, {hours('lost_gbp_max', 3)} AS lost_gbp
        FROM lost_hour GROUP BY ALL ORDER BY ALL""",
    "days": "SELECT station_id, CAST(day AS VARCHAR) AS day, trips, ebike_trips FROM trips_day ORDER BY ALL",
    "plan": """
        SELECT concat_ws('-', day_type, shift, area, van, stop) AS id, day_type, shift, area, van, stop, minute, action,
               station_id, name, bikes, on_board, km, saves_gbp
        FROM refill_plan ORDER BY day_type, shift, area, van, stop""",
}


QUESTIONS = {
    "Which stations in Camden lose the most money?": """SELECT name, round(lost_gbp_week, 2) AS lost_gbp_week, worst_hour
FROM station_summary
WHERE borough = 'Camden'
ORDER BY lost_gbp_week DESC
LIMIT 5""",
    "Where do we need bikes before the weekday morning rush?": """SELECT name, borough, from_hour, bikes_to_bring
FROM van_list
WHERE day_type = 'weekday' AND from_hour BETWEEN 5 AND 9
ORDER BY priority
LIMIT 5""",
    "Are e-bikes more popular at weekends?": """SELECT CASE WHEN isodow(day) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type,
       round(100.0 * SUM(ebike_trips) / SUM(trips), 1) AS ebike_percent
FROM trips_day
GROUP BY day_type
ORDER BY day_type""",
    "Which boroughs lose the largest share of their revenue?": """SELECT borough, round(100 * loss_rate, 1) AS lost_percent,
       round(lost_gbp_week, 2) AS lost_gbp_week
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
    os.makedirs(out, exist_ok=True)
    db = duckdb.connect(database, read_only=True)
    data = {name: rows(db, sql) for name, sql in QUERIES.items()}
    data["borders"] = borders(db)
    db.close()
    data["asked"] = example_questions(database)
    for name, table in data.items():
        with open(f"{out}/{name}.json", "w") as file:
            json.dump(table, file, separators=(",", ":"), default=str, allow_nan=False)
        print(f"{name:10} {len(table):>7,} rows  {os.path.getsize(f'{out}/{name}.json') / 1000:>6.0f} kB")


if __name__ == "__main__":
    choices = [config.DATABASE, config.SUMMARY_DATABASE]
    build(sys.argv[1] if len(sys.argv) > 1 else next(path for path in choices if os.path.exists(path)))
