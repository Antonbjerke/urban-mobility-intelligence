"""Build the database: raw files -> clean tables -> summary tables.

    python src/build_database.py

Safe to run again and again: files that are already loaded are skipped,
and the summary tables are rebuilt with the new data.
"""
import argparse
import glob
import os

import duckdb

import config
import refill_plan
from boroughs import find_borough, find_zone, load_boroughs

# Errors caused by the content of a file. Errors in the SQL itself are not caught:
# they would hit every file, so the build must stop and show them.
BROKEN_FILE = (duckdb.InvalidInputException, duckdb.ConversionException, duckdb.IOException)

# The whole name has to match, so a copy like 'bikepoint_2026-12-01_0800 (1).json.gz' is not counted twice.
SNAPSHOTS = "bikepoint_????-??-??_????.json.gz"


def read_sql(name):
    with open(f"sql/{name}") as file:
        return file.read()


def set_variables(db, from_date, to_date):
    """Make the assumptions in config.py available inside the SQL files."""
    variables = {
        "from_date": from_date,
        "to_date": to_date,
        "walk_metres": config.WALK_METRES,
        "give_up_per_metre": config.GIVE_UP_PER_METRE,
        "income_per_trip": config.INCOME_PER_TRIP,
        "max_minutes": config.MAX_SNAPSHOT_MINUTES,
        "van_capacity": refill_plan.CAPACITY,
    }
    for name, value in variables.items():
        db.execute(f"SET VARIABLE {name} = ?", [value])


def new_files(db, pattern):
    loaded = {row[0] for row in db.execute("SELECT filename FROM loaded_files").fetchall()}
    return [path for path in sorted(glob.glob(pattern)) if os.path.basename(path) not in loaded]


def run_script(db, sql, parameters):
    """Run a file with several statements. Only some of them use the parameters."""
    for statement in duckdb.extract_statements(sql):
        needed = {k: v for k, v in parameters.items() if k in statement.named_parameters}
        db.execute(statement, needed)


def load_batch(db, sql, paths):
    """Load files and remember them in one transaction: all or nothing."""
    db.execute("BEGIN")
    try:
        run_script(db, sql, {"files": paths})
        if db.execute("SELECT COUNT(DISTINCT ts_utc) FROM batch").fetchone()[0] < len(paths):
            raise duckdb.InvalidInputException("no usable stations in the file")
        for path in paths:
            db.execute("INSERT INTO loaded_files VALUES (?)", [os.path.basename(path)])
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise


def load_snapshots(db, raw_dir, batch_size):
    paths = new_files(db, f"{raw_dir}/{SNAPSHOTS}")
    print(f"{len(paths)} new snapshot files")
    sql = read_sql("02_load_snapshots.sql")

    for start in range(0, len(paths), batch_size):
        batch = paths[start:start + batch_size]
        try:
            load_batch(db, sql, batch)
        except BROKEN_FILE:
            # One broken file must not stop the rest: retry one by one.
            for path in batch:
                try:
                    load_batch(db, sql, [path])
                except BROKEN_FILE as error:
                    print(f"  SKIPPED {os.path.basename(path)}: {str(error).splitlines()[0]}")
        print(f"  {min(start + batch_size, len(paths))} / {len(paths)}")


def load_trips(db, trips_dir):
    paths = sorted(glob.glob(f"{trips_dir}/*JourneyDataExtract*.csv"))
    if not paths:
        raise SystemExit(f"No journey files in {trips_dir}. Run: python src/download_trips.py")
    run_script(db, read_sql("03_load_trips.sql"), {"files": paths})


def add_boroughs(db):
    boroughs = load_boroughs()
    rows = db.execute("SELECT station_id, lat, lon FROM stations").fetchall()
    for station_id, lat, lon in rows:
        db.execute(
            "UPDATE stations SET borough = ?, zone = ? WHERE station_id = ?",
            [find_borough(lat, lon, boroughs), find_zone(lat, lon), station_id],
        )


def print_result(db):
    snapshots, first, last, hours = db.execute(
        "SELECT COUNT(*), MIN(ts_london), MAX(ts_london), SUM(minutes) / 60 FROM snapshots").fetchone()
    trips, matched = db.execute(
        "SELECT COUNT(*), AVG(CASE WHEN start_station_id IS NULL THEN 0 ELSE 1 END) FROM trips").fetchone()
    low, likely, high, pounds = db.execute("""
        SELECT SUM(lost_trips_week_low), SUM(lost_trips_week), SUM(lost_trips_week_high), SUM(lost_gbp_week)
        FROM station_summary""").fetchone()
    print(f"\nSnapshots:  {snapshots:,} from {first} to {last} ({hours:,.0f} hours covered)")
    print(f"Trips:      {trips:,} ({matched:.1%} matched to a station)")
    print(f"Lost trips per week: about {likely:,.0f}, worth £{pounds:,.0f} (range {low:,.0f} to {high:,.0f} trips)")


def build(database, raw_dir, trips_dir, from_date, to_date, is_demo=False, low_memory=False):
    if not os.path.exists(database) and not glob.glob(f"{raw_dir}/{SNAPSHOTS}"):
        raise SystemExit(f"No snapshots in {raw_dir}. Run src/collector.py first, or try the demo data (see the README).")
    os.makedirs(os.path.dirname(database), exist_ok=True)
    db = duckdb.connect(database)
    if low_memory:
        db.execute("SET memory_limit = '450MB'")
        db.execute("SET threads = 1")
        db.execute("SET preserve_insertion_order = false")
    set_variables(db, from_date, to_date)
    db.execute(read_sql("01_schema.sql"))
    load_snapshots(db, raw_dir, batch_size=20 if low_memory else 100)
    if db.execute("SELECT COUNT(*) FROM station_status WHERE ts_utc::DATE BETWEEN ?::DATE AND ?::DATE",
                  [from_date, to_date]).fetchone()[0] == 0:
        raise SystemExit(f"No snapshots between {from_date} and {to_date}. "
                         "Set ANALYSIS_FROM and ANALYSIS_TO in src/config.py to the days you have collected.")
    add_boroughs(db)
    load_trips(db, trips_dir)
    db.execute(read_sql("04_summary.sql"))
    db.execute("CREATE OR REPLACE TABLE build_info AS SELECT ?::BOOLEAN AS is_demo, "
               "?::DATE AS from_date, ?::DATE AS to_date, now()::TIMESTAMP AS built_at",
               [is_demo, from_date, to_date])
    print_result(db)
    db.close()
    refill_plan.build(database)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", help="build data/demo.duckdb from simulated snapshots")
    parser.add_argument("--low-memory", action="store_true", help="for the small cloud server (1 GB memory)")
    arguments = parser.parse_args()

    if arguments.demo:
        build(config.DEMO_DATABASE, "data/demo_raw", config.TRIPS_DIR, "2026-11-30", "2026-12-13",
              is_demo=True, low_memory=arguments.low_memory)
    else:
        build(config.DATABASE, config.RAW_DIR, config.TRIPS_DIR, config.ANALYSIS_FROM, config.ANALYSIS_TO,
              low_memory=arguments.low_memory)
