"""AI assistant: a question in plain English -> SQL -> an answer from the database.

    export ANTHROPIC_API_KEY=...
    python src/ask.py "Which station in Camden loses the most money?"

The model only writes SQL. It never sees the data and never invents a number:
every figure in the answer comes from the database, and the SQL is always shown.
"""
import re
import sys
import threading

import duckdb

import config

MODEL = "claude-haiku-5-5"
MAX_ROWS = 200
TIMEOUT_SECONDS = 20

# Only the summary tables are described. They are small, and the definitions
# (what counts as empty, lost, a week) are already built in.
SCHEMA = """
station_summary: one row per docking station. 'week' = a normal week of 7 days.
  station_id, name, borough, zone ('central','inner','outer'), docks,
  trips_week, revenue_week (GBP),
  lost_trips_week, lost_gbp_week (GBP, everyone who meets an empty station gives up),
  lost_gbp_week_min (GBP, customers walk to a station within 300 m if it has bikes),
  blocked_returns_week (arrivals that met a full station),
  empty_hours_day, full_hours_day, worst_day_type ('weekday','weekend'), worst_hour (0-23),
  loss_rank, loss_rank_borough (1 = loses the most)

borough_summary: one row per borough.
  borough, stations, trips_week, revenue_week, lost_gbp_week, lost_gbp_week_min,
  avg_lost_per_station, median_lost_per_station, worst_station, loss_rate (share of revenue)

lost_hour: one row per station, day type and hour. Join station_summary on station_id.
  station_id, day_type ('weekday','weekend'), hour (0-23), days_per_week,
  empty_share, full_share (0 to 1), trips_out, trips_in (average per day in that hour),
  lost_trips_max, lost_gbp_max, blocked_returns (average per day in that hour)

van_list: the worst three hours per station and day type, ranked for the vans.
  priority, day_type, station_id, name, borough, zone, from_hour, to_hour, empty_share,
  lost_trips, lost_gbp, bikes_to_bring, take_from, take_from_metres

trips_day: journeys per station and day, from TfL's journey files (Nov-Dec 2025).
  station_id, day (DATE), trips, ebike_trips, revenue
"""

INSTRUCTIONS = f"""You translate questions about London's bike hire scheme into one DuckDB SQL query.

Tables:
{SCHEMA}
Rules:
- Answer with the SQL only: one SELECT statement, no explanation.
- Use only the tables and columns above.
- Match names loosely: name ILIKE '%soho%'.
- Always include the name of the station or borough, and round GBP to 2 decimals.
- If the question cannot be answered from these tables, answer exactly: CANNOT_ANSWER
"""


def ask_model(messages):
    import anthropic
    client = anthropic.Anthropic()      # reads ANTHROPIC_API_KEY from the environment
    response = client.messages.create(
        model=MODEL, max_tokens=1000, system=INSTRUCTIONS, messages=messages)
    text = "".join(block.text for block in response.content if block.type == "text")
    return re.sub(r"^```(?:sql)?\s*|\s*```$", "", text.strip())


def check_sql(sql):
    """Never trust generated SQL. Exactly one statement, and it must be a SELECT."""
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as error:
        raise ValueError(f"Not valid SQL: {error}")
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Only a single SELECT statement is allowed.")


def open_locked(database):
    """Read only, no access to files or the internet, and no way to switch that back on.
    DuckDB wants the same settings on every connection in a program,
    so the dashboard uses this function too."""
    return duckdb.connect(database, read_only=True,
                          config={"enable_external_access": "false", "lock_configuration": "true"})


def run_sql(sql, database):
    """Run a checked query with a row limit and a time limit."""
    check_sql(sql)
    db = open_locked(database)
    timer = threading.Timer(TIMEOUT_SECONDS, db.interrupt)
    timer.start()
    try:
        return db.execute(f"SELECT * FROM (\n{sql.rstrip().rstrip(';')}\n) LIMIT {MAX_ROWS}").df()
    finally:
        timer.cancel()
        db.close()


def ask(question, database, model=ask_model):
    """Return (sql, table). If the first query fails, the model gets one chance to fix it."""
    messages = [{"role": "user", "content": question}]
    sql = model(messages)
    if "CANNOT_ANSWER" in sql:
        return None, None
    try:
        return sql, run_sql(sql, database)
    except (ValueError, duckdb.Error) as error:
        messages += [{"role": "assistant", "content": sql},
                     {"role": "user", "content": f"That query failed: {error}\nWrite a corrected query."}]
        sql = model(messages)
        return sql, run_sql(sql, database)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit('Usage: python src/ask.py "your question"')
    query, table = ask(" ".join(sys.argv[1:]), config.DATABASE)
    if query is None:
        print("That question cannot be answered from this data.")
    else:
        print(query, "\n")
        print(table.to_string(index=False))
