"""The planner and the check of the plan, with a few invented stations in a row."""
import check_plan
import numpy as np
import pytest
import refill_plan


def make_shift(turned_away, lost=None, spare=None, docks=30, gap=0.005):
    """Stations in a row, about 560 m apart. turned_away: {(station, day, hour): trips}."""
    size = 1 + max(max(key[0] for key in turned_away), max(spare or [0]))
    days = 1 + max(key[1] for key in turned_away)
    stations = [{"station_id": i, "name": f"Station {i}", "borough": "Test", "lat": 51.5 + i * gap, "lon": -0.1, "docks": docks}
                for i in range(size)]
    away, gave_up, bikes = np.zeros((size, days, 24)), np.zeros((size, days, 24)), np.zeros((size, 24), int)
    for key, trips in turned_away.items():
        away[key], gave_up[key] = trips, (lost or turned_away)[key]
    for station, number in (spare or {}).items():
        bikes[station] = number
    return refill_plan.Shift(stations, away, gave_up, bikes, 5 * 60, 11 * 60)


def test_value_of_a_refill_is_an_average_over_real_days():
    # Five days. On two of them 10 customers are turned away between 9 and 10, on the others none.
    shift = make_shift({(0, 0, 9): 10, (0, 1, 9): 10, (0, 4, 9): 0})
    nine = (9 - 5) * 60 // refill_plan.STEP
    assert shift.need[nine, 0] == 10                            # enough on four days out of five
    assert shift.won[nine, 0, 10] == pytest.approx(4)           # 10 trips on two days of five
    assert shift.won[nine, 0, 5] == pytest.approx(2)            # half the bikes, half the trips
    assert shift.won[nine + 6, 0, 10] == pytest.approx(2)       # at 09:30 half of the hour is gone


def test_plan_moves_bikes_from_the_station_with_spare_bikes_to_the_empty_one():
    shift = make_shift({(1, 0, 9): 10}, spare={0: 20})
    route = shift.plan(vans=1)[0]
    assert [(stop[1], stop[2], stop[3], stop[4]) for stop in route] == [("pick up", 0, 18, 18), ("leave", 1, 10, 8)]


def test_van_does_not_cross_the_city_for_one_stop():
    assert make_shift({(1, 0, 9): 10}, spare={0: 20}, gap=0.020).plan() != []        # 2.9 km by road
    assert make_shift({(1, 0, 9): 10}, spare={0: 20}, gap=0.022).plan() == []        # 3.2 km by road


def test_plan_does_nothing_without_spare_bikes():
    assert make_shift({(1, 0, 9): 10}, spare={0: 6}).plan() == []       # two are left behind, four is too few


def test_every_stop_is_finished_before_the_shift_ends():
    # Every second station has bikes to give, and the others lose trips all morning: the van is never done.
    shift = make_shift({(i, 0, hour): 3 for i in range(1, 60, 2) for hour in range(5, 14)}, spare={i: 20 for i in range(0, 60, 2)}, gap=0.002)
    route = shift.plan(vans=1)[0]
    finished = [stop[0] + refill_plan.STOP_MINUTES + stop[3] * refill_plan.BIKE_MINUTES for stop in route]
    assert 10 * 60 < max(finished) <= 11 * 60


def test_drive_only_counts_bikes_that_were_there():
    route = [(8 * 60, "pick up", 0, 10, 10, 0.0, 0.0), (8 * 60 + 30, "leave", 1, 10, 0, 1.0, 5.0)]
    status = np.full((2, 2, check_plan.SLOTS), 10)
    trips = np.zeros((2, 2, 24))
    trips[0, 1, 9], trips[1, 1, 9] = 8, 4                       # 8 turned away between 9 and 10, half of them gave up
    assert check_plan.drive(route, status, trips) == (4, 8, 0)
    status[0, 0] = 6                                            # only 6 bikes there: 4 can be taken, half of what is needed
    assert check_plan.drive(route, status, trips) == (2, 4, 0)
    status[0, 0, -1] = 1                                        # and later that evening the station needed three of them
    assert check_plan.drive(route, status, trips) == (2, 4, 3)
