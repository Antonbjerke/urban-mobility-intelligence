"""The collector, with a fake answer instead of TfL's API."""
import gzip
import json
import types
from datetime import datetime, timedelta, timezone

import collector
import pytest


def api_station(docks, bikes, empty_docks, minutes_old=1):
    modified = (datetime.now(timezone.utc) - timedelta(minutes=minutes_old)).isoformat()
    values = {"NbDocks": docks, "NbBikes": bikes, "NbEmptyDocks": empty_docks}
    return {"commonName": "Alpha Street, Soho",
            "additionalProperties": [{"key": key, "value": str(value), "modified": modified} for key, value in values.items()]}


def run(monkeypatch, folder, stations, status_code=200):
    """Run the collector once in an empty folder. Returns the files it saved."""
    monkeypatch.chdir(folder)
    answer = types.SimpleNamespace(status_code=status_code, json=lambda: stations)
    monkeypatch.setattr(collector.requests, "get", lambda url, timeout: answer)
    collector.run_once()
    return list(folder.glob("data/raw/*.json.gz"))


def test_the_newest_update_anywhere_decides_how_old_the_data_is():
    quiet, busy = api_station(10, 5, 5, minutes_old=300), api_station(10, 5, 5, minutes_old=2)
    assert collector.data_age_minutes([quiet, busy]) == pytest.approx(2, abs=0.1)


def test_full_and_empty_from_the_customers_point_of_view():
    full = collector.clean_station(api_station(docks=20, bikes=15, empty_docks=0))       # five broken docks
    assert collector.status(full) == "FULL"
    assert collector.status(collector.clean_station(api_station(20, 0, 20))) == "EMPTY"


def test_snapshot_is_saved_exactly_as_it_came(monkeypatch, tmp_path, capsys):
    stations = [api_station(20, 15, 0), api_station(20, 0, 20), api_station(10, 12, 0)]
    file, = run(monkeypatch, tmp_path, stations)
    assert json.load(gzip.open(file, "rt")) == stations
    assert "2 stations | 15 bikes | 1 empty | 1 full | 1 skipped" in capsys.readouterr().out


def test_old_data_and_failed_answers_are_not_saved(monkeypatch, tmp_path, capsys):
    assert run(monkeypatch, tmp_path, [api_station(20, 0, 0, minutes_old=61)]) == []
    assert run(monkeypatch, tmp_path, [], status_code=500) == []
    log = capsys.readouterr().out
    assert "STALE" in log and "API ERR" in log
