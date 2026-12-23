"""The AI assistant without the AI: everything around the model can be tested with fixed answers."""
import re
import sys
import types

import ask
import check_assistant
import duckdb
import pandas as pd
import pytest


@pytest.mark.parametrize("sql", [
    "DROP TABLE trips",
    "DELETE FROM trips",
    "SELECT 1; DROP TABLE trips",
    "COPY trips TO 'out.csv'",
    "ATTACH 'other.db'",
    "not sql at all",
])
def test_assistant_refuses_anything_but_one_select(database, sql):
    with pytest.raises(ValueError):
        ask.run_sql(sql, database)


def test_assistant_cannot_read_files(database):
    with pytest.raises(duckdb.Error):
        ask.run_sql("SELECT * FROM read_csv('requirements.txt')", database)


def test_assistant_stops_a_query_that_is_too_large_or_too_slow(database, monkeypatch):
    assert len(ask.run_sql("SELECT name FROM station_summary, range(1000)", database)) == ask.MAX_ROWS
    with pytest.raises(ValueError):                                                 # few rows, but megabytes of text
        ask.run_sql("SELECT repeat(name, 100000) FROM station_summary", database)
    monkeypatch.setattr(ask, "TIMEOUT_SECONDS", 0.2)
    with pytest.raises(duckdb.InterruptException):                                  # takes seconds if nobody stops it
        ask.run_sql("SELECT sum(range) FROM station_summary, range(1_000_000_000)", database)


def test_assistant_works_while_the_dashboard_is_reading(database):
    with ask.open_locked(database):
        assert len(ask.run_sql("SELECT name FROM station_summary", database)) == 3


def test_assistant_gets_one_chance_to_fix_its_query(database):
    answers = iter(["SELECT nam FROM station_summary",
                    "SELECT name FROM station_summary ORDER BY loss_rank LIMIT 1"])
    sql, table = ask.ask("Which station loses the most?", database, model=lambda messages: next(answers))
    assert table.iloc[0, 0] == "Alpha Street, Soho"


def test_assistant_admits_what_it_cannot_answer(database):
    assert ask.ask("What is the weather?", database, model=lambda messages: "CANNOT_ANSWER") == (None, None)


TABLE = pd.DataFrame({"name": ["Waterloo Station 3"], "lost_trips_week": [83.7], "worst_hour": [9], "share": [0.057]})
NAMES = ["Waterloo Station 3", "Bow Road Station"]


@pytest.mark.parametrize("sentence, shown", [
    ("Waterloo Station 3 loses about 84 trips a week, 6% of its trips. The worst hour is 09:00.", True),
    ("Waterloo Station 3 loses about 350 trips a week.", False),        # a number that is not in the result
    ("Bow Road Station loses about 84 trips a week.", False),           # a station that is not in the result
    ("Yes, it loses 500 trips a week.", False),                         # repeats a wrong number from the question
])
def test_plain_answer_is_only_shown_if_it_matches_the_result(sentence, shown):
    answer = ask.explain("Is it true that it loses 500 trips?", TABLE, NAMES, model=lambda messages: sentence)
    assert answer == (sentence if shown else None)


AREAS = pd.DataFrame({"borough": ["Westminster", "Camden"], "lost_trips_week": [989.2, 250.4]})
ROADS = pd.DataFrame({"name": ["Waterloo Station 3, Waterloo", "Waterloo Station 1, Waterloo"], "lost": [21.6, 9.8], "worst_hour": [9, 8]})


@pytest.mark.parametrize("table, sentence, shown", [
    (AREAS, "Westminster loses about 989 trips a week and Camden about 250.", True),
    (AREAS, "Camden loses about 989 trips a week and Westminster about 250.", False),
    (AREAS, "No, Camden loses about 250 trips a week, while Westminster loses about 989.", True),
    (AREAS, "Of the 2 areas, Camden loses 989.", False),
    (ROADS, "Waterloo Station 3 loses about 22 trips a week, and the worst hour is 09:00.", True),
    (ROADS, "Waterloo Station 1 loses about 22 trips a week.", False),
    (ROADS, "Waterloo Station 1, Waterloo loses about 10 trips a week and is worst at 09:00.", False),
])
def test_no_name_gets_another_ones_number(table, sentence, shown):
    names = ["Westminster", "Camden", "Waterloo Station 3, Waterloo", "Waterloo Station 1, Waterloo"]
    assert ask.explain("Why does Camden lose more than Westminster?", table, names, model=lambda messages: sentence) == (sentence if shown else None)


def test_assistant_must_read_from_the_data(database):
    with pytest.raises(ValueError):
        ask.run_sql("SELECT 50000 AS lost_trips", database)


def test_exam_for_the_assistant_can_tell_right_from_wrong(database):
    answers = {question: sql or "CANNOT_ANSWER" for question, sql, _ in check_assistant.QUESTIONS}
    assert check_assistant.check(database, lambda messages: answers[messages[0]["content"]], lambda messages: "Fine.") \
        == len(check_assistant.QUESTIONS)
    guess = "SELECT 'Somewhere' AS name, count(*) + 98765 AS number FROM station_summary"
    assert check_assistant.check(database, lambda messages: guess, lambda messages: "Fine.") == 0


@pytest.mark.parametrize("sentence", [
    "It loses about 84 trips a week, almost a hundred.",
    "It loses half of its trips.",
    "Waterloo Station 3 is worst. Read more at https://example.com",
    "Waterloo Station 3 loses **84** trips.",
    "Waterloo Station 3 loses 84 trips a week, seven times more than last year.",
])
def test_words_and_links_that_cannot_be_checked_are_not_shown(sentence):
    assert ask.explain("Which station is worst?", TABLE, NAMES, model=lambda messages: sentence) is None


def test_small_numbers_as_words_are_checked_too():
    five = pd.concat([TABLE] * 5)
    assert ask.explain("Which?", five, NAMES, model=lambda messages: "These are the five worst stations.")
    assert ask.explain("Which?", five, NAMES, model=lambda messages: "These are the eight worst stations.") is None


def test_the_model_knows_the_real_columns(database):
    """If a column is renamed in the SQL but not in the text for the model, every question about it fails."""
    words = set(re.findall(r"\w+", ask.SCHEMA))
    with duckdb.connect(database, read_only=True) as db:
        columns = {column[0] for table in ask.TABLES for column in db.execute(f"SELECT * FROM {table} LIMIT 0").description}
    assert columns - words == {"lat", "lon", "running_share"}                       # not needed for questions
    assert {word for word in words if "_" in word} - columns - ask.TABLES == set()


def fake_api(monkeypatch, text, stop_reason="end_turn"):
    answer = types.SimpleNamespace(stop_reason=stop_reason, content=[types.SimpleNamespace(type="text", text=text)])
    client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **settings: answer))
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=lambda: client))


def test_sql_is_found_inside_a_chatty_answer(monkeypatch):
    fake_api(monkeypatch, "Here is the query:\n```sql\nSELECT 1\n```\nIt counts to one.")
    assert ask.ask_model([]) == "SELECT 1"


def test_answer_that_was_cut_off_is_not_used(monkeypatch):
    fake_api(monkeypatch, "SELECT name FROM station_summary WHERE", stop_reason="max_tokens")
    with pytest.raises(ValueError):
        ask.ask_model([])
