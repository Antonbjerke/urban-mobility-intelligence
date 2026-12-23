"""AI assistant: a question in plain English -> SQL -> an answer from the database.

    export ANTHROPIC_API_KEY=...
    python src/ask.py "Which station in Camden loses the most trips?"

The model is used twice: first to write the SQL, then to put the result into plain words.
Neither answer is trusted. The SQL is checked before it runs, and the sentence is checked against the result:
a number, station or area that is not in the result means that only the table is shown.
The model can still misread a question, so the SQL is always available.
"""
import re
import sys
import threading

import duckdb

import config

MODEL = "claude-haiku-5-5"
MAX_ROWS = 200
MAX_BYTES = 1_000_000
TIMEOUT_SECONDS = 20

# Only the summary tables are described. They are small, and the definitions
# (what counts as empty, lost, a week) are already built in.
SCHEMA = """
station_summary: one row per docking station. 'week' = a normal week of 7 days.
  station_id, name, borough, zone ('central','inner','outer'), docks,
  trips_week (trips that normally start here; 0 = no journeys last year, so the loss is unknown),
  lost_trips_week (the likely number of trips lost because the station was empty),
  lost_trips_week_low (if everyone walks to a bike within 300 m), lost_trips_week_high (if everyone gives up),
  lost_gbp_week (value of lost_trips_week in GBP, at TfL's average income per trip),
  blocked_returns_week (arrivals that met a full station),
  empty_hours_day, full_hours_day, worst_day_type ('weekday','weekend'), worst_hour (0-23),
  loss_rank, loss_rank_borough (1 = loses the most trips)

borough_summary: one row per borough.
  borough, stations, trips_week, lost_trips_week, lost_gbp_week,
  avg_lost_per_station, median_lost_per_station (trips a week), worst_station, loss_rate (share of trips, 0 to 1)

lost_hour: one row per station, day type and hour. Join station_summary on station_id.
  station_id, day_type ('weekday','weekend'), hour (0-23), days_per_week,
  empty_share, full_share (0 to 1), trips_out, trips_in (average per day in that hour),
  lost_trips, lost_trips_low, lost_trips_high, blocked_returns (average per day in that hour)

refill_list: the worst three hours per station and day type, most lost trips first.
  priority, day_type, station_id, name, borough, zone, from_hour, to_hour, empty_share,
  lost_trips (average per day in those hours), bikes_to_bring (enough on four days out of five, at most 20 = one van)

trips_day: journeys per station and day, from TfL's journey files (16 November to 15 December 2025).
  station_id, day (DATE), trips, ebike_trips
"""
TABLES = set(re.findall(r"^(\w+):", SCHEMA, re.MULTILINE))

INSTRUCTIONS = f"""You translate questions about London's bike hire scheme into one DuckDB SQL query.

Tables:
{SCHEMA}
Rules:
- Answer with the SQL only: one SELECT statement, no explanation.
- Use only the tables and columns above.
- Match names loosely: name ILIKE '%soho%'.
- Always include the name of the station or borough, and round to at most 1 decimal.
- If the question is about the loss at one station, include trips_week.
- If the question claims something that may be wrong, select the true value instead of repeating the claim.
- If the question cannot be answered from these tables, answer exactly: CANNOT_ANSWER
"""


SUMMARY_INSTRUCTIONS = """You explain a query result to a manager who is not technical.

- At most two short sentences in plain English. Answer the question first.
- Use only numbers that are in the table. Do not calculate new ones.
- Write numbers with digits, and round to whole trips and whole pounds. Write hours as 08:00.
- Lost trips and their value are estimates: write 'about'. If trips_week is 0 the loss is unknown, not zero.
- If the question claims something that the table does not show, say so.
- No column names, no SQL, no markdown, no links.
"""

# A number written as a word cannot be compared with the table, and links or markup do not belong in an answer.
NOT_ALLOWED = re.compile(r"\b(dozen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion"
                         r"|half|twice|double|triple)s?\b|\d\s?[km]\b|://|www\.|[<>\[\]{}`*#|]", re.IGNORECASE)
SMALL_NUMBERS = dict(zip("two three four five six seven eight nine ten eleven twelve".split(), range(2, 13)))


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
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL)
    return (fenced.group(1) if fenced else text).strip()


def check_sql(sql):
    """Never trust generated SQL. Exactly one statement, and it must be a SELECT from our own tables."""
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as error:
        raise ValueError(f"Not valid SQL: {error}")
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Only a single SELECT statement is allowed.")


def open_locked(database):
    """Read only, no access to files or the internet, limited memory, and no way to change that.
    DuckDB wants the same settings on every connection in a program,
    so the dashboard uses this function too."""
    return duckdb.connect(database, read_only=True, config={
        "enable_external_access": "false", "memory_limit": "500MB", "max_temp_directory_size": "0MB",
        "lock_configuration": "true"})


def run_sql(sql, database):
    """Run a checked query with a row limit and a time limit."""
    check_sql(sql)
    sql = sql.rstrip().rstrip(";")
    db = open_locked(database)
    timer = threading.Timer(TIMEOUT_SECONDS, db.interrupt)
    timer.start()
    try:
        used = db.get_table_names(sql)
        if not used or not used <= TABLES:
            raise ValueError(f"The query must read from these tables and nothing else: {', '.join(sorted(TABLES))}.")
        table = db.execute(f"SELECT * FROM (\n{sql}\n) LIMIT {MAX_ROWS}").df()
        if table.memory_usage(deep=True).sum() > MAX_BYTES:
            raise ValueError("The result is too large.")
        return table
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
    """'about 1,271 at 08:00' -> [(1271.0, 0), (8.0, 0)] as (value, decimals). 'three' counts as 3."""
    text = re.sub(r"(\d{1,2}):00", r"\1", text)
    text = re.sub(r"[A-Za-z]+", lambda word: str(SMALL_NUMBERS.get(word[0].lower(), word[0])), text)
    found = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    return [(float(n.replace(",", "")), len(n.partition(".")[2])) for n in found]


def only_known_numbers(sentence, table, row_count=None):
    """True if every number in the sentence is in the table (rounding allowed).
    Numbers from the question do not count: the question may be wrong."""
    row_count = row_count or len(table)
    known = [row_count] if row_count < MAX_ROWS else []
    for cell in table.to_numpy().ravel():
        if isinstance(cell, str):
            known += [value for value, _ in numbers_in(cell)]      # 'Waterloo Station 3'
        elif cell is not None and cell == cell:                    # skip empty cells
            try:
                known.append(float(cell))
                if 0 <= float(cell) <= 1:
                    known.append(float(cell) * 100)                # 0.06 may be written as 6%
            except (TypeError, ValueError):
                known += [value for value, _ in numbers_in(str(cell))]
    return all(any(round(k, decimals) == value for k in known)
               for value, decimals in numbers_in(sentence))


def right_number_for_each_name(sentence, table, names):
    """True if no station or area gets another one's number: what comes after a name has to be in a row with that name.
    'Westminster loses about 990 trips and Camden 250' is fine, the other way around is not."""
    known, rows = set(names), {}
    for number, row in enumerate(table.itertuples(index=False)):
        for cell in row:
            if isinstance(cell, str) and cell in known:
                rows.setdefault(cell.split(",")[0], []).append(number)       # 'Exhibition Road, Knightsbridge'
    if not rows:
        return True
    longest_first = "|".join(re.escape(name) for name in sorted(rows, key=len, reverse=True))
    found = list(re.finditer(rf"\b({longest_first})\b", sentence))
    ends = [match.start() for match in found[1:]] + [len(sentence)]
    return all(only_known_numbers(sentence[match.end():end], table.iloc[rows[match[1]]], len(table))
               for match, end in zip(found, ends))


def only_known_names(sentence, question, table, names):
    """True if every station and area in the sentence is in the result or was asked about."""
    allowed = " ".join([question] + [cell for cell in table.to_numpy().ravel() if isinstance(cell, str)]).lower()
    return all(name.lower() in allowed for name in names if name.lower() in sentence.lower())


def all_names(database):
    """Every station and borough name, for the check above."""
    db = open_locked(database)
    try:
        return [row[0] for row in db.execute(
            "SELECT name FROM station_summary UNION SELECT borough FROM borough_summary").fetchall()]
    finally:
        db.close()


def explain(question, table, names, model=None):
    """Put the result into one or two plain sentences, or None if they cannot be trusted."""
    if table.empty:
        return "Nothing in the data matches that question."
    model = model or (lambda messages: ask_model(messages, SUMMARY_INSTRUCTIONS))
    cut = f"\n(Only the first {MAX_ROWS} rows. Do not say how many there are.)" if len(table) == MAX_ROWS else ""
    content = f"Question: {question}\n\nResult:\n{table.head(20).to_csv(index=False)[:4000]}{cut}"
    sentence = model([{"role": "user", "content": content}])
    trusted = (not NOT_ALLOWED.search(sentence) and only_known_numbers(sentence, table)
               and only_known_names(sentence, question, table, names) and right_number_for_each_name(sentence, table, names))
    return sentence if trusted else None


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit('Usage: python src/ask.py "your question"')
    text = " ".join(sys.argv[1:])
    path = config.find_database()
    query, table = ask(text, path)
    if query is None:
        print("That question cannot be answered from this data.")
    else:
        print(explain(text, table, all_names(path)) or "Here is the result:", "\n")
        print(table.to_string(index=False), "\n")
        print(query)
