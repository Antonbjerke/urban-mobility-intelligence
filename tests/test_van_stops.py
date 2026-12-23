"""The van stops that the data shows, and what happens if the vans do something else."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import build_database
import duckdb
import numpy as np
import pytest
import van_stops
from test_pipeline import summary

DAY = date(2026, 12, 2)


def stops_in(bikes, trips=("2025-12-03 23:00",), no_journeys=False):
    """Bikes at one station every five minutes from 08:00. Returns the van stops that the SQL finds."""
    start = datetime(2026, 12, 2, 8, 0)
    status = [(f"{start + timedelta(minutes=5 * i):%Y-%m-%d %H:%M}", number) for i, number in enumerate(bikes)]
    db = summary(status, trips, docks=30)
    db.execute("UPDATE station_status SET docks = 30, empty_docks = 30 - bikes")
    if no_journeys:
        db.execute("DELETE FROM trips")
    db.execute(build_database.read_sql("05_van_stops.sql"))
    return db.execute("SELECT action, bikes_before, bikes, needed FROM van_stops ORDER BY started").fetchall()


def test_a_van_that_unloads_for_ten_minutes_is_one_stop():
    # 6 bikes and then 4 more. Later in the day the lowest number is 3, so 7 of the 10 bikes were needed.
    assert stops_in([1, 1, 7, 11, 11, 9] + [7] * 40 + [3] * 10) == [("drop off", 1, 10, 7)]
    # The van had just begun when the second snapshot was taken, so the station had 1 bike before it came, not 3.
    assert stops_in([1, 3, 9, 9]) == [("drop off", 1, 8, 0)]
    # A station without journeys last year has no record to compare with, but it has vans.
    assert stops_in([0, 0, 9, 9], no_journeys=True) == [("drop off", 0, 9, 0)]


def test_jumps_close_after_each_other_are_one_stop_and_later_ones_are_not():
    assert [stop[2] for stop in stops_in([0, 0, 5, 5, 11, 11])] == [11]             # ten minutes apart
    assert [stop[2] for stop in stops_in([0, 0, 5, 5, 5, 5, 5, 11, 11])] == [5, 6]  # 25 minutes apart


def test_bikes_were_needed_if_customers_empty_the_station_within_a_day():
    six_bikes = [0, 0, 6, 6] + [5] * 20
    assert stops_in(six_bikes)[0] == ("drop off", 0, 6, 1)
    assert stops_in(six_bikes + [15] * 24 + [12, 9, 5, 2, 0])[0] == ("drop off", 0, 6, 6)       # empty, although a new van came
    assert stops_in(six_bikes + [0] * 5)[0] == ("drop off", 0, 6, 1)                            # emptied by a van


def test_customers_and_closed_stations_are_not_vans():
    assert stops_in([10, 6, 10, 6, 10]) == []                                       # never five at once
    group_of_ten = [f"2025-12-03 08:{minute:02d}" for minute in range(60)] * 2      # last year ten left in five minutes
    assert stops_in([20, 10, 2], group_of_ten) == []
    assert [stop[0] for stop in stops_in([20, 10, 2])] == ["pick up"]               # but not at this station
    assert [stop[2] for stop in stops_in([20, 20, 9, 9], group_of_ten)] == [11]     # and eleven were never seen
    assert stops_in([12, None, None, 2, 2]) == []                                   # closed for fifteen minutes


def test_groups_of_customers_that_look_like_a_van_are_counted():
    # Station 1: ten bikes at once on Wednesday, more than ever on the other days. That looks like a van.
    # Station 2: ten at once on two days, so neither is a record. Station 3: four, too few for a van.
    db = duckdb.connect()
    db.execute("CREATE TABLE trips AS SELECT TIMESTAMP '2025-12-04 23:00' AS start_time")
    db.execute("""CREATE TABLE customer_jumps AS SELECT station_id, slot::TIMESTAMP AS slot, bikes FROM (VALUES
        (1, '2025-12-03 08:00', 10), (1, '2025-12-03 09:00', 2), (1, '2025-12-04 08:00', 6),
        (2, '2025-12-03 08:00', 10), (2, '2025-12-04 08:00', 10), (3, '2025-12-03 08:00', 4)) AS t(station_id, slot, bikes)""")
    assert van_stops.false_alarms(db) == {"weekday": 0.5}               # one in two days


def small_world(bikes, customers, give_up=1.0, km=1.0, returns=0.0, forecast=(0, 0)):
    """Two stations with 30 docks. bikes and customers: one row for every five minutes, one column per station.
    forecast: the customers that are expected at each station in the next three hours."""
    bikes, customers = np.array(bikes), np.array(customers, float)
    shape = bikes.shape
    return SimpleNamespace(
        stations=[{"station_id": 1}, {"station_id": 2}], km=np.array([[0, km], [km, 0]]), docks=np.array([30, 30]),
        bikes=bikes, free=30 - bikes, is_open=np.ones(shape, bool), is_empty=bikes == 0, customers=customers,
        returns=np.full(shape, returns), give_up=np.full(shape, give_up), day=np.array([DAY] * shape[0]),
        weekend=np.zeros(shape[0], int), hour=np.full(shape[0], 8),
        forecast={(0, 8): np.array([np.maximum(coming - np.arange(31), 0) for coming in forecast])})


def to_station_2(world, t, station, load, now):
    return 1


def test_the_bikes_serve_customers_at_the_other_station():
    # The van leaves 5 bikes at station 2 instead, which is empty. One customer comes there every five minutes.
    # One km is four minutes, so the bikes are there one step later. They are gone after five customers.
    world = small_world([[12, 0]] * 2 + [[17, 0]] * 10, [[0, 1]] * 12, give_up=0.5)
    trips, moves = van_stops.replay(world, [(2, 2, 0, "drop off", 5, 12)], to_station_2)
    assert moves == [(DAY, 0, 1, 1.0)]
    assert trips[DAY] == pytest.approx([5 * 0.5, 0])


def test_the_van_drives_on_only_if_the_bikes_win_back_more_there():
    def moved(rule, before=12, km=1.0, forecast=(0, 40)):
        world = small_world([[before, 0]] * 2 + [[before + 5, 0]] * 10, [[0, 1]] * 12, km=km, forecast=forecast)
        return len(van_stops.replay(world, [(2, 2, 0, "drop off", 5, before)], rule)[1]) == 1
    assert moved(van_stops.ten_bikes_already) and moved(van_stops.follow_the_forecast)
    assert not moved(van_stops.ten_bikes_already, before=9) and moved(van_stops.follow_the_forecast, before=9)
    assert not moved(van_stops.ten_bikes_already, km=2.1)
    assert not moved(van_stops.ten_bikes_already, forecast=(40, 3))         # a rush is coming to the first station
    nobody_comes = small_world([[0, 0]], [[0, 0]])
    assert van_stops.follow_the_forecast(nobody_comes, 0, 1, 5, np.array([0, 0])) == 1      # nothing to win anywhere, so it stays


def test_without_vans_customers_find_the_station_empty():
    # The van brings 3 bikes to an empty station, and one is taken every five minutes: 3, 2, 1, 0, 0, 0.
    # Without the van the station is empty from the start, so three customers are lost.
    # When it has been empty in reality too, nothing is different any more: the four bikes returned later are really there.
    world = small_world([[0, 9], [3, 9], [2, 9], [1, 9], [0, 9], [0, 9], [4, 9], [3, 9], [2, 9]], [[1, 0]] * 9)
    trips, _ = van_stops.replay(world, [(1, 1, 0, "drop off", 3, 0)], van_stops.stay_at_home)
    assert trips[DAY] == pytest.approx([0, 3])
    # And where a van collected the last 5 bikes, five customers get one.
    world = small_world([[5, 9]] + [[0, 9]] * 8, [[1, 0]] * 9)
    trips, _ = van_stops.replay(world, [(1, 1, 0, "pick up", 5, 5)], van_stops.stay_at_home)
    assert trips[DAY] == pytest.approx([5, 0])


def test_extra_bikes_only_count_until_the_next_van():
    world = small_world([[17, 0]] * 4 + [[17, 8]] * 8, [[0, 1]] * 12)
    stops = [(1, 1, 0, "drop off", 5, 12), (4, 4, 1, "drop off", 8, 0)]
    trips, _ = van_stops.replay(world, stops, to_station_2)
    assert trips[DAY] == pytest.approx([2, 0])


@pytest.mark.parametrize("action, load, lost", [("drop off", 8, 5), ("pick up", 5, 0), ("pick up", 3, 2)])
def test_missing_bikes_are_only_replaced_by_a_van_that_collects(action, load, lost):
    # The first van takes its bikes to station 2, so five are missing. Then a second van comes, and after that the last five
    # bikes are taken. If the second van brought bikes, all five customers are lost. If it collected three, it takes none now,
    # and two are still missing.
    world = small_world([[9, 9]] * 4 + [[bikes, 9] for bikes in (5, 4, 3, 2, 1, 0)], [[0, 0]] * 4 + [[1, 0]] * 6)
    trips, _ = van_stops.replay(world, [(1, 1, 0, "drop off", 5, 0), (3, 3, 0, action, load, 9)],
                                lambda world, t, station, load, now: 1 if t == 0 else station)
    assert trips[DAY][1] == pytest.approx(lost)


def test_a_full_station_gets_the_missing_bikes_back_unless_it_is_counted_strictly():
    # The station is full, and one customer returns a bike every five minutes. In reality there was no room for it.
    # After six of them nothing is missing any more. Counted strictly they do not come, and five customers are lost later.
    world = small_world([[30, 9]] * 8 + [[bikes, 9] for bikes in (5, 4, 3, 2, 1, 0)], [[0, 0]] * 8 + [[1, 0]] * 6, returns=1.0)
    stop = [(1, 1, 0, "drop off", 5, 25)]
    assert van_stops.replay(world, stop, to_station_2)[0][DAY][1] == 0
    assert van_stops.replay(world, stop, to_station_2, strict=True)[0][DAY][1] == pytest.approx(5)


def test_customers_after_a_refill_are_compared_with_other_days():
    # On an ordinary day one bike is taken every five minutes. After the van two are taken every five minutes.
    ordinary = [[21 - i, 5] for i in range(20)]
    refilled = [[0, 5]] * 3 + [[25 - 2 * i, 5] for i in range(10)]
    world = small_world(ordinary + refilled, [[1, 0]] * 33)
    pairs = van_stops.bikes_taken_after_refills(world, [(23, 23, 0, "drop off", 25, 0)])
    assert pairs[0][0] / pairs[0][1] == pytest.approx(2)
    pairs = van_stops.bikes_taken_after_refills(world, [(23, 23, 0, "drop off", 25, 9)])
    assert pairs.sum() == 0                             # the station was not empty, so nobody had been waiting for the van
