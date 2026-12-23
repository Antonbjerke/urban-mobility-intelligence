"""Copy only the summary tables to a small file.

    python src/export_summary.py

The full database is large because it holds every snapshot. The dashboard and the
AI assistant only read the summary tables, so this file is all they need.
"""
import os
import sys

import duckdb

import config

TABLES = ["station_summary", "borough_summary", "zone_hour", "lost_hour", "lost_day", "spare_bikes", "days",
          "refill_list", "refill_plan", "plan_test", "moved_bikes", "van_stops", "van_test", "forecast_test",
          "trips_day", "build_info"]


def export(source, target):
    if not os.path.exists(source):
        raise SystemExit(f"{source} does not exist. Run: python src/build_database.py")
    part = target + ".part"             # a failed export must not destroy the last good file
    if os.path.exists(part):
        os.remove(part)
    db = duckdb.connect(part)
    db.execute(f"ATTACH '{source}' AS full_db (READ_ONLY)")
    for table in TABLES:
        db.execute(f"CREATE TABLE {table} AS SELECT * FROM full_db.{table}")
        rows = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        print(f"{table:16} {rows:>7,} rows")
    db.close()
    os.replace(part, target)
    print(f"\n{target}: {os.path.getsize(target) / 1e6:.1f} MB")


if __name__ == "__main__":
    export(sys.argv[1] if len(sys.argv) > 1 else config.DATABASE, config.SUMMARY_DATABASE)
