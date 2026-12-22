"""AI assistant: a question in plain English -> SQL -> an answer from the database.

    export ANTHROPIC_API_KEY=...
    python src/ask.py "Which station in Camden loses the most money?"

The model is used twice: first to write the SQL, then to put the result into plain words.
It cannot invent a figure: the numbers come from the database, and a sentence that contains
a number that is not in the result is thrown away. The table and the SQL are always available.
"""
import os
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


SUMMARY_INSTRUCTIONS = """You explain a query result to a manager who is not technical.

- At most two short sentences in plain English. Answer the question first.
- Use only numbers that are in the table. Do not calculate new ones.
- Round pounds to whole pounds. Write hours as 08:00.
- Lost trips and lost money are estimates: write 'about' or 'up to'.
- No column names, no SQL, no markdown.
"""


def ask_model(messages, instructions=INSTRUCTIONS):
    import anthropic
    client = anthropic.Anthropic()      # reads ANTHROPIC_API_KEY from the environment
    response = client.messages.create(
        model=MODEL,
        max_tokens=4000,                # the model's thinking counts too, so leave room
        output_config={"effort": "low"},
        system=instructions,
        messages=messages)
    if response.stop_reason != "end_turn":
        raise ValueError(f"The model did not finish its answer ({response.stop_reason}).")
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


def numbers_in(text):
    """'about £1,271 at 08:00' -> [(1271.0, 0), (8.0, 0)] as (value, decimals)."""
    text = re.sub(r"(\d{1,2}):00", r"\1", text)
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    return [(float(n.replace(",", "")), len(n.partition(".")[2])) for n in found]


def only_known_numbers(sentence, question, table):
    """True if every number in the sentence is in the table (rounding allowed) or the question."""
    known = [value for value, _ in numbers_in(question)] + [len(table)]
    for cell in table.to_numpy().ravel():
        if isinstance(cell, str):
            known += [value for value, _ in numbers_in(cell)]      # 'Waterloo Station 3'
        elif cell is not None and cell == cell:                    # skip empty cells
            try:
                known += [float(cell), float(cell) * 100]          # 0.06 may be written as 6%
            except (TypeError, ValueError):
                known += [value for value, _ in numbers_in(str(cell))]
    return all(any(round(k, decimals) == value for k in known)
               for value, decimals in numbers_in(sentence))


def explain(question, table, model=None):
    """Put the result into one or two plain sentences, or None if they cannot be trusted."""
    if table.empty:
        return "Nothing in the data matches that question."
    model = model or (lambda messages: ask_model(messages, SUMMARY_INSTRUCTIONS))
    content = f"Question: {question}\n\nResult:\n{table.head(20).to_csv(index=False)}"
    sentence = model([{"role": "user", "content": content}])
    return sentence if only_known_numbers(sentence, question, table) else None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit('Usage: python src/ask.py "your question"')
    text = " ".join(sys.argv[1:])
    path = config.DATABASE if os.path.exists(config.DATABASE) else config.SUMMARY_DATABASE
    query, table = ask(text, path)
    if query is None:
        print("That question cannot be answered from this data.")
    else:
        print(explain(text, table) or "Here is the result:", "\n")
        print(table.to_string(index=False), "\n")
        print(query)
