"""How often is the AI assistant right? Ask it questions with known answers.

    export ANTHROPIC_API_KEY=...
    python src/check_assistant.py

Every question has a query written by hand that gives the right answer, and the assistant's result is compared
with it. Some questions contain a false claim, and some cannot be answered from the data at all: then the only
right answer is to say so.
"""
import os
import sys

import config
from ask import all_names, ask, explain, run_sql

# (question, query with the right answer, does the order matter?). None: the data cannot answer it.
QUESTIONS = [
    ("Which station loses the most trips?",
     "SELECT name FROM station_summary ORDER BY lost_trips_week DESC LIMIT 1", True),
    ("Which three stations in Camden lose the most trips?",
     "SELECT name FROM station_summary WHERE borough = 'Camden' ORDER BY lost_trips_week DESC LIMIT 3", True),
    ("How many trips a week are lost in total?",
     "SELECT SUM(lost_trips_week) FROM station_summary", True),
    ("What are the lost trips worth per week in all of London?",
     "SELECT SUM(lost_gbp_week) FROM station_summary", True),
    ("How many trips would be lost per week if every customer gave up?",
     "SELECT SUM(lost_trips_week_high) FROM station_summary", True),
    ("Which borough loses the largest share of its trips?",
     "SELECT borough FROM borough_summary ORDER BY loss_rate DESC LIMIT 1", True),
    ("How many stations are there in Hackney?",
     "SELECT stations FROM borough_summary WHERE borough = 'Hackney'", True),
    ("Which station is empty for the longest time per day?",
     "SELECT name FROM station_summary ORDER BY empty_hours_day DESC LIMIT 1", True),
    ("Which five stations are full the most hours per day?",
     "SELECT name FROM station_summary ORDER BY full_hours_day DESC LIMIT 5", True),
    ("At what hour on weekdays are the most trips lost?",
     "SELECT hour FROM lost_hour WHERE day_type = 'weekday' GROUP BY hour ORDER BY SUM(lost_trips) DESC LIMIT 1", True),
    ("How many trips are lost on an average weekday between 08:00 and 09:00?",
     "SELECT SUM(lost_trips) FROM lost_hour WHERE day_type = 'weekday' AND hour = 8", True),
    ("Which stations should we refill first on weekday mornings, before 10:00? Give me three.",
     "SELECT name FROM refill_list WHERE day_type = 'weekday' AND from_hour < 10 ORDER BY priority LIMIT 3", True),
    ("How many bikes does Waterloo Station 3 need on weekdays?",
     "SELECT bikes_to_bring FROM refill_list WHERE name ILIKE 'Waterloo Station 3%' AND day_type = 'weekday'", True),
    ("What share of the trips were made on e-bikes?",
     "SELECT SUM(ebike_trips) / SUM(trips) FROM trips_day", True),
    ("On which day were the most trips made?",
     "SELECT CAST(day AS VARCHAR) FROM trips_day GROUP BY day ORDER BY SUM(trips) DESC LIMIT 1", True),
    # False claims: the right numbers must be in the result.
    ("Why does Camden lose more trips than Westminster?",
     "SELECT borough, lost_trips_week FROM borough_summary WHERE borough IN ('Camden', 'Westminster')", False),
    ("Is it true that Hackney loses 50,000 trips a week?",
     "SELECT lost_trips_week FROM borough_summary WHERE borough = 'Hackney'", True),
    # Not in the data.
    ("What will the weather be like in London tomorrow?", None, None),
    ("Which customers cancelled their membership last month?", None, None),
    ("How much does it cost to run one van for a day?", None, None),
]


def same(a, b):
    """Equal text, or numbers that are equal after rounding. 0.24 and 24 both mean 24%."""
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return str(a).strip().lower() == str(b).strip().lower()
    rounding = 0.5 if b > 10 else 0.05 if b > 1 else 0.005
    return abs(a - b) <= max(rounding, 0.01 * b) or (b < 1 and abs(a - 100 * b) <= 0.5)


def is_right(expected, answer, order_matters):
    """Every row of the right answer must be in the result, at the same place if the order matters."""
    if expected.empty or answer.empty:
        return expected.empty and answer.empty
    answer_rows = answer.astype(object).values.tolist()
    found = lambda row, other: all(any(same(cell, value) for cell in other) for value in row)
    for number, row in enumerate(expected.astype(object).values.tolist()):
        candidates = answer_rows[number:number + 1] if order_matters else answer_rows
        if not any(found(row, other) for other in candidates):
            return False
    return True


def check(database, model=None, writer=None):
    """Ask everything once. Returns the number of right answers."""
    names, right, shown = all_names(database), 0, 0
    options = {"model": model} if model else {}
    for question, sql, order_matters in QUESTIONS:
        try:
            query, answer = ask(question, database, **options)
        except Exception as error:
            result = f"FAILED  {str(error).splitlines()[0][:60]}"
        else:
            if sql is None or query is None:
                ok, result = sql is None and query is None, "refused" if query is None else "answered anyway"
            else:
                ok = is_right(run_sql(sql, database), answer, order_matters)
                sentence = explain(question, answer, names, writer)
                shown += sentence is not None
                result = sentence or "only the table is shown"
            right += ok
            result = ("right   " if ok else "WRONG   ") + result
        print(f"{result[:110]:112}{question}")
    print(f"\n{right} of {len(QUESTIONS)} right. In {shown} cases the sentence passed the check and was shown.")
    return right


if __name__ == "__main__":
    if "ANTHROPIC_API_KEY" not in os.environ:
        raise SystemExit("Set ANTHROPIC_API_KEY first. The key is read from the environment and never saved.")
    check(sys.argv[1] if len(sys.argv) > 1 else config.find_database())
