"""The van stops that the data shows, and what happens if a van goes somewhere else."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import build_database
import numpy as np
import pytest
import van_stops
from test_pipeline import summary

DAY = date(2026, 12, 2)


def stops_in(bikes, trips=("2025-12-03 23:00",)):
    """Bikes at one station every five minutes from 08:00. Returns the van stops that the SQL finds."""
    start = datetime(2026, 12, 2, 8, 0)
    status = [(f"{start + timedelta(minutes=5 * i):%Y-%m-%d %H:%M}", number) for i, number in enumerate(bikes)]
    db = summary(status, trips, docks=30)
    db.execute("UPDATE station_status SET docks = 30, empty_docks = 30 - bikes")
    db.execute(build_database.read_sql("05_van_stops.sql"))
    return db.execute("SELECT action, bikes_before, bikes, needed_3h, needed_day FROM van_stops ORDER BY started").fetchall()


def test_a_van_that_unloads_for_ten_minutes_is_one_stop():
    # 6 bikes and then 4 more. Afterwards the lowest number is 7 within three hours and 3 later in the day.
    bikes = [1, 1, 7, 11, 11, 9] + [7] * 40 + [3] * 10
    assert stops_in(bikes) == [("drop off", 1, 10, 3, 7)]


def test_jumps_close_after_each_other_are_one_stop_and_later_ones_are_not():
    assert [stop[2] for stop in stops_in([0, 0, 5, 5, 11, 11])] == [11]             # ten minutes apart
    assert [stop[2] for stop in stops_in([0, 0, 5, 5, 5, 5, 5, 11, 11])] == [5, 6]  # 25 minutes apart


def test_bikes_after_the_next_van_do_not_count():
    # The first van brings 10. Before the next one the station never has fewer than 8, so 2 were needed.
    assert stops_in([0, 0, 10, 10, 8, 8, 8, 2, 2, 0, 0])[0] == ("drop off", 0, 10, 2, 2)


def test_customers_and_closed_stations_are_not_vans():
    assert stops_in([10, 6, 10, 6, 10]) == []                                       # never five at once
    busy = [f"2025-12-03 08:{minute:02d}" for minute in range(60)] * 2              # 120 customers in a normal hour
    assert stops_in([20, 10, 2], busy) == []                                        # ten in five minutes is normal here
    assert [stop[0] for stop in stops_in([20, 10, 2])] == ["pick up"]               # but not without customers
    assert stops_in([12, None, None, 2, 2]) == []                                   # closed for fifteen minutes


def small_world(bikes, customers, give_up=1.0, km=1.0):
    """Two stations with 30 docks. bikes and customers: one row for every five minutes, one column per station."""
    bikes, customers = np.array(bikes), np.array(customers, float)
    shape = bikes.shape
    return SimpleNamespace(
        stations=[{"station_id": 1}, {"station_id": 2}], km=np.array([[0, km], [km, 0]]), docks=np.array([30, 30]),
        bikes=bikes, free=30 - bikes, is_open=np.ones(shape, bool), is_empty=bikes == 0, customers=customers,
        coming_customers=customers * 36, returns=np.zeros(shape), give_up=np.full(shape, give_up),
        day=np.array([DAY] * shape[0]), weekend=np.zeros(shape[0], int), hour=np.full(shape[0], 8))


def test_ten_bikes_already_means_drive_on():
    # The van leaves 5 bikes at station 1, which had 12. Station 2 is empty, and one customer comes every five minutes.
    # One km is four minutes, so the bikes are there one step later. They are gone after five customers.
    world = small_world([[17, 0]] * 12, [[0, 1]] * 12, give_up=0.5)
    trips, moves = van_stops.replay(world, [(2, 2, 0, "drop off", 5, 12)], van_stops.rule_of_thumb)
    assert moves == [(DAY, 0, 1, 1.0)]
    assert trips[DAY] == pytest.approx([5 * 0.5, 0])


def test_the_van_stays_if_the_station_has_few_bikes_or_the_other_one_is_too_far_away():
    stop = [(2, 2, 0, "drop off", 5, 9)]
    assert van_stops.replay(small_world([[14, 0]] * 12, [[0, 1]] * 12), stop, van_stops.rule_of_thumb)[1] == []
    assert van_stops.replay(small_world([[17, 0]] * 12, [[0, 1]] * 12, km=2.1), stop, van_stops.rule_of_thumb)[1] == []


def test_the_forecast_knows_where_a_rush_is_coming():
    # Station 1 has 12 bikes, but 40 customers are coming. Station 2 is empty, and three are coming.
    bikes, stop = np.arange(31), [(2, 2, 0, "drop off", 5, 12)]
    world = small_world([[17, 0]] * 12, [[1, 0.1]] * 12)
    world.forecast = {(0, 8): np.array([np.maximum(40 - bikes, 0), np.maximum(3 - bikes, 0)])}
    assert len(van_stops.replay(world, stop, van_stops.rule_of_thumb)[1]) == 1
    assert van_stops.replay(world, stop, van_stops.with_forecast)[1] == []

    # The other way round, and only 5 bikes at station 1: one rule asks for ten bikes before the van drives on.
    world = small_world([[10, 0]] * 12, [[0.1, 1]] * 12)
    world.forecast = {(0, 8): np.array([np.maximum(3 - bikes, 0), np.maximum(40 - bikes, 0)])}
    assert van_stops.replay(world, stop, van_stops.with_forecast)[1] == []
    assert len(van_stops.replay(world, stop, van_stops.always_the_best)[1]) == 1


def test_without_the_van_customers_find_the_station_empty():
    # The van brings 3 bikes to an empty station, and one is taken every five minutes: 3, 2, 1, 0, 0, 0.
    # Without the van the station is empty from the start: one customer is lost in each of the five periods after it.
    world = small_world([[0, 9], [3, 9], [2, 9], [1, 9], [0, 9], [0, 9], [0, 9]], [[1, 0]] * 7)
    trips, _ = van_stops.replay(world, [(1, 1, 0, "drop off", 3, 0)], van_stops.nowhere)
    assert trips[DAY] == pytest.approx([0, 3])          # the customers after 09:20 were lost in reality too


def test_the_next_van_brings_the_station_back_to_what_really_happened():
    world = small_world([[17, 0]] * 4 + [[17, 8]] * 8, [[0, 1]] * 12)
    stops = [(1, 1, 0, "drop off", 5, 12), (4, 4, 1, "drop off", 8, 0)]
    trips, _ = van_stops.replay(world, stops, van_stops.rule_of_thumb)
    assert trips[DAY] == pytest.approx([2, 0])          # the extra bikes only count until the real van came


def test_customers_after_a_refill_are_compared_with_other_days():
    # On an ordinary day one bike is taken every five minutes. After the van two are taken every five minutes.
    ordinary = [[21 - i, 5] for i in range(20)]
    refilled = [[0, 5]] * 3 + [[25 - 2 * i, 5] for i in range(10)]
    world = small_world(ordinary + refilled, [[1, 0]] * 33)
    pairs = van_stops.bikes_taken_after_refills(world, [(23, 23, 0, "drop off", 25, 0)])
    assert pairs[0][0] / pairs[0][1] == pytest.approx(2)
