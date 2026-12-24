"""The forecast, with cases that can be checked with pen and paper."""
import math
from datetime import date, datetime
from types import SimpleNamespace

import check_forecast
import forecast
import history
import numpy as np
import pytest
from test_pipeline import summary


def ahead(customers, returns, docks=10, hours=1):
    """One station, the same number of customers and returned bikes every hour."""
    empty, find_none = forecast.look_ahead(np.full((hours, 1), customers), np.full((hours, 1), returns), np.array([docks]))
    return empty[0], find_none[0]


def test_one_bike_and_one_customer_an_hour():
    # Customers come at random (Poisson). The chance that none comes in an hour is e^-1 = 37%.
    empty, find_none = ahead(customers=1.0, returns=0.0)
    assert empty[1] == pytest.approx(1 - math.exp(-1), abs=0.002)
    assert find_none[1] == pytest.approx(math.exp(-1), abs=0.002)       # one is expected, and one bike is there most of the time
    assert (empty[0], find_none[0]) == pytest.approx((1, 1))            # with no bike the customer always finds it empty


def test_a_station_with_one_dock_is_empty_half_of_the_time_in_the_end():
    # One customer and one returned bike an hour. A bike that finds no free dock goes elsewhere, so there is never more than one.
    assert ahead(1.0, 1.0, docks=1, hours=1)[0][1] == pytest.approx(0.5 * (1 - math.exp(-2)), abs=0.002)
    assert ahead(1.0, 1.0, docks=1, hours=8)[0][1] == pytest.approx(0.5, abs=0.002)


def test_more_bikes_never_turn_more_customers_away():
    empty, find_none = ahead(customers=20.0, returns=12.0, docks=30, hours=3)
    assert (np.diff(find_none[:31]) < 0).all() and (np.diff(empty[:31]) <= 0).all()
    assert find_none[0] < 60 and 0 <= empty.min() and empty.max() <= 1


def test_the_next_hour_is_a_mix_of_two_hours():
    normal = np.zeros((2, 24, 1))
    normal[0, 16], normal[0, 17], normal[1, 0] = 4, 8, 100
    wednesday = datetime(2026, 12, 2, 16, 45)
    assert forecast.coming_hours(normal, wednesday, 1)[0, 0] == pytest.approx(4 / 4 + 8 * 3 / 4)
    friday = datetime(2026, 12, 4, 23, 30)                              # after midnight it is Saturday
    assert forecast.coming_hours(normal, friday, 1)[0, 0] == pytest.approx(50)


def test_live_forecast_names_the_station_that_needs_bikes(database, monkeypatch, capsys):
    # In the test database A has 12 customers between 8 and 9 on weekdays. C is far away. D is closed.
    live = {1: (2, 8), 2: (0, 10), 3: (9, 1), 4: (0, 0)}
    monkeypatch.setattr(forecast, "read_live", lambda: {n: {"bikes": b, "empty_docks": f} for n, (b, f) in live.items()})

    hour = 8

    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            return cls(2026, 12, 2, hour, 0, tzinfo=zone)
    monkeypatch.setattr(forecast, "datetime", Clock)
    forecast.main(database)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "London, Wednesday 08:00. 1 stations are empty now."
    # Ten customers are too many for two bikes. But a station that has bikes runs out 0.7 times as often as calculated.
    assert lines[4].split() == ["2", "70%", "7", "8", "Alpha", "Street,", "Soho"] and len(lines) == 5

    hour = 2                                                            # nobody comes at night: say so, not an empty table
    forecast.main(database)
    assert capsys.readouterr().out.splitlines()[-1] == "No station needs more bikes in the next 3 hours."


def test_the_correction_is_measured_against_the_calculation():
    # Calculated: 80% every time, and the forecast has multiplied it by 0.7. It happened 4 times out of 10, half as often as calculated.
    chance, happened = np.full((1, 12), 0.8 * forecast.STILL_HAS_BIKES), np.arange(12)[None] < 4
    use = np.arange(12)[None] < 10
    assert check_forecast.right_correction(chance, happened, use) == pytest.approx(0.5)


def test_the_next_three_hours_start_when_the_van_is_there():
    values = np.arange(50.0)[:, None]                                   # one row every five minutes: 36 rows are three hours
    assert history.coming_sum(values)[0, 0] == sum(range(36))
    assert history.coming_sum(values, wait=6)[0, 0] == sum(range(6, 42))
    assert history.coming_sum(values, wait=6)[40, 0] == sum(range(46, 50))      # the last rows have less than three hours left


def test_a_list_catches_the_trips_that_are_lost_at_its_own_stations():
    lost = np.zeros((1, 30))
    lost[0, 29] = 5
    assert check_forecast.caught(lost, lost) == 1               # a list of 20 with the right station first
    assert check_forecast.caught(-lost, lost) == 0              # and one with the right station last


def test_the_usual_list_has_not_seen_the_week_it_is_tested_on():
    world = SimpleNamespace(day=np.array([date(2026, 12, 2), date(2026, 12, 9)]), hour=np.array([8, 8]),
                            weekend=np.array([0, 0]), stations=[{}])
    assert check_forecast.usual(world, np.array([0, 1]), np.array([[1.0], [3.0]])).tolist() == [[3.0], [1.0]]


def test_forecast_is_compared_with_simple_guesses(tmp_path, capsys):
    # Two weekdays. Station 1 has 2 bikes in the morning, runs out at 9:30 and gets bikes again at 13:00.
    # The forecast warns at 8:00 and at 9:00, and only the second warning is right. While the station is empty nothing is counted.
    status = [(f"2026-12-0{day} {minute // 60:02d}:{minute % 60:02d}", 0 if 570 <= minute < 780 else 2)
              for day in (2, 9) for minute in range(0, 24 * 60, 5)]
    path = str(tmp_path / "small.duckdb")
    db = summary(status, [f"2025-12-03 {hour:02d}:10" for hour in range(8, 12)] * 3)
    db.execute("UPDATE lost_hour SET trips_in = 1 WHERE station_id = 1 AND hour >= 10")      # an empty station may get a bike back
    db.execute(f"ATTACH '{path}' AS file")
    db.execute("COPY FROM DATABASE memory TO file")
    db.close()
    check_forecast.check(path)
    text = capsys.readouterr().out
    assert "it finds 100% of them, and 50% of the warnings are right" in text
    assert "perfect, seen afterwards            100%" in text
    # Every whole hour but the last, at two stations, without the six hours when station 1 was empty already.
    groups = text.split("number of forecasts\n")[1].split("   Stations that are empty now")[0].splitlines()
    assert sum(int(group.split()[-1]) for group in groups) == 2 * 47 - 6
