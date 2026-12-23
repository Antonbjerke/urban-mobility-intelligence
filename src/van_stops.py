"""What do TfL's own vans do today, and which of their stops could be swapped for better ones?

    python src/van_stops.py

1. sql/05_van_stops.sql finds the stops in the collected data, because a van moves many bikes at once.
2. When a van fills an empty station, do the customers come? Compared with other days at the same station and hour.
3. Every real stop is done again: the same van, the same time and the same bikes. But if the station already has
   ten bikes, the van drives on to a station within 2 km that needs them more.

It needs the full database, with every snapshot. The results are saved in van_stops and van_test.
"""
import math
import sys
from datetime import datetime

import duckdb
import numpy as np

import config
from build_database import read_sql
from forecast import HOURS, coming_hours, look_ahead
from history import PER_HOUR, History
from refill_plan import DETOUR, SPEED_KMH

ENOUGH = 10                 # a station with this many bikes does not need more right now
ALMOST_EMPTY = 2            # a station with this many or fewer does
MAX_KM = 2                  # how far the van drives on, by road


def load_stops(db, world):
    """The van stops as rows and columns in the history: (started, finished, station, action, bikes, bikes before)."""
    return [(world.row_of_time[started], world.row_of_time[finished], world.column_of_station[station_id], action, bikes, before)
            for station_id, action, started, finished, bikes, before in db.execute("""
                SELECT station_id, action, started, finished, bikes, bikes_before FROM van_stops
                ORDER BY finished, station_id""").fetchall() if station_id in world.column_of_station]


def forecast_for_every_hour(world):
    """Customers who will find the station empty in the next three hours, for every number of bikes it can have.
    Made in the middle of each hour. Any Wednesday and any Saturday will do."""
    result = {}
    for weekend, date in ((0, 2), (1, 5)):
        for hour in range(24):
            now = datetime(2026, 12, date, hour, 30)
            hours = (coming_hours(normal, now, HOURS) for normal in (world.taken, world.returned))
            result[weekend, hour] = look_ahead(*hours, world.docks)[1]
    return result


def bikes_taken_after_refills(world, stops):
    """Bikes taken in the three hours after a van filled an empty station, and how many it is on other days
    at the same station and hour. One pair of numbers per day."""
    periods, bikes = len(world.bikes), world.bikes
    taken = np.zeros(bikes.shape)
    taken[:-1] = np.maximum(bikes[:-1] - bikes[1:], 0)
    normal_minute = np.zeros(bikes.shape, bool)         # room to give and to take, and no van at the station
    normal_minute[:-1] = (bikes[:-1] >= 3) & (world.free[:-1] >= 3) & world.is_open[1:]
    after_a_van = np.zeros(bikes.shape, bool)
    for started, finished, station, _, _, _ in stops:
        normal_minute[max(started - 2, 0):finished + 2, station] = False
        after_a_van[started:finished + 1 + HOURS * PER_HOUR, station] = True

    clock = world.weekend * 24 + world.hour
    total, count = np.zeros((2, 48, bikes.shape[1]))
    other_days = normal_minute & ~after_a_van
    np.add.at(total, clock, taken * other_days)
    np.add.at(count, clock, other_days)
    usual = np.where(count >= PER_HOUR, total / np.maximum(count, 1), np.nan)       # at least one hour of data

    result = {day: [0.0, 0.0] for day in world.day}
    for _, finished, station, action, _, before in stops:
        if action == "drop off" and before <= 1:
            for t in range(finished + 2, min(finished + 2 + HOURS * PER_HOUR, periods)):
                if normal_minute[t, station] and not np.isnan(usual[clock[t], station]):
                    result[world.day[t]][0] += taken[t, station]
                    result[world.day[t]][1] += usual[clock[t], station]
    return np.array(list(result.values()))


# ---- Four ways to choose where the bikes go. now: bikes at every station when the van comes.

def nowhere(world, t, station, load, now):
    """What if the van had left no bikes at all? Shows what the vans are worth today."""
    return None


def rule_of_thumb(world, t, station, load, now):
    """Ten bikes already? Drive on to the almost empty station where most trips would be lost."""
    lost = world.coming_customers[t] * world.give_up[t]
    lost[(now > ALMOST_EMPTY) | (world.km[station] > MAX_KM) | ~world.is_open[t]] = 0
    return lost.argmax() if now[station] >= ENOUGH and lost.max() > 0 else station


def trips_won_back(world, t, station, load, now):
    """What the bikes are worth at every station within reach, judging from the forecast."""
    room = np.minimum(world.bikes[t] + world.free[t], world.docks)
    after = np.minimum(now + load, np.maximum(room, now))
    customers, rows = world.forecast[world.weekend[t], world.hour[t]], np.arange(len(now))
    won = (customers[rows, now] - customers[rows, after]) * world.give_up[t]
    won[(world.km[station] > MAX_KM) | ~world.is_open[t]] = 0
    return won


def with_forecast(world, t, station, load, now):
    """Ten bikes already? Drive on to the station where the forecast says that the bikes win back most trips."""
    return always_the_best(world, t, station, load, now) if now[station] >= ENOUGH else station


def always_the_best(world, t, station, load, now):
    """Ten bikes or not: drive on whenever the forecast says that the bikes win back more trips somewhere else."""
    won = trips_won_back(world, t, station, load, now)
    return won.argmax() if won.max() > won[station] else station


def replay(world, stops, choose):
    """Do every real stop again, but let choose() decide where the bikes go.
    Returns the trips won and lost per day compared with what really happened, and every move."""
    visits, drop_offs = {}, {}
    for started, finished, station, action, load, _ in stops:
        visits.setdefault(started, []).append((station, load if action == "pick up" else 0))
        if action == "drop off":
            drop_offs.setdefault(finished, []).append((station, load))

    extra = np.zeros(len(world.stations))       # bikes more (+) or fewer (-) than the station really had
    trips = {day: np.zeros(2) for day in world.day}
    moves, on_the_way = [], []
    for t in range(len(world.bikes)):
        bikes, free, is_open, customers = world.bikes[t], world.free[t], world.is_open[t], world.customers[t]
        for station, picked_up in visits.get(t, []):
            # The next van takes extra bikes with it. If bikes are missing, it picks up fewer, but it never brings more.
            extra[station] = min(extra[station] + picked_up, 0)
        for move in [m for m in on_the_way if m[0] <= t]:
            extra[move[1]] += move[2]
            on_the_way.remove(move)

        for station, load in drop_offs.get(t, []):
            now = bikes + extra
            for _, other, coming in on_the_way:
                now[other] += coming
            now[station] -= load                # before the van came
            now = np.clip(np.round(now), 0, world.docks).astype(int)
            new = choose(world, t, station, load, now)
            if new is None:
                extra[station] -= load
            elif new != station:
                leave = min(load, max(min(bikes[new] + free[new], world.docks[new]) - now[new], 0))
                minutes = world.km[station, new] / SPEED_KMH * 60
                extra[station] -= leave
                on_the_way.append((t + max(1, math.ceil(minutes / 5)), new, leave))
                moves.append((world.day[t], station, int(new), world.km[station, new]))

        # Nobody can take a bike that is not there, or leave one without a free dock.
        extra = np.where(is_open, np.clip(extra, -bikes, free), extra)
        # Extra bikes: customers who found the station empty get one now.
        served = np.where(world.is_empty[t], np.clip(extra, 0, customers), 0)
        # Missing bikes: customers who got one of the last bikes find the station empty now.
        turned_away = np.where(is_open & (bikes > 0) & (bikes + extra <= 0), customers, 0)
        trips[world.day[t]] += served @ world.give_up[t], turned_away @ world.give_up[t]
        extra -= served
        # A full station has room now if bikes are missing, so bikes that could not be returned are returned.
        extra += np.where(is_open & (extra < 0) & (free == 0), np.minimum(-extra, world.returns[t]), 0)
    return trips, moves


def interval(pairs, compare):
    """95% interval: the same calculation on days drawn at random from the days we have."""
    random = np.random.default_rng(1)
    answers = [compare(pairs[random.integers(0, len(pairs), len(pairs))].sum(axis=0)) for _ in range(4000)]
    return np.quantile(answers, [0.025, 0.975])


def main(database):
    db = duckdb.connect(database)
    db.execute(read_sql("05_van_stops.sql"))
    kinds = dict(db.execute("SELECT day, day_type FROM days").fetchall())

    print("Per day                   stops   bikes   needed in 3 hours   needed in a day   ten bikes there already")
    for day_type, action, stops, bikes, soon, later, enough in db.execute(f"""
            SELECT day_type, action, COUNT(*) / n, SUM(bikes) / n, SUM(needed_3h) / SUM(bikes), SUM(needed_day) / SUM(bikes),
                   AVG(CASE WHEN bikes_before >= {ENOUGH} THEN 1.0 ELSE 0 END)
            FROM van_stops JOIN (SELECT day_type, COUNT(*) AS n FROM days GROUP BY 1) USING (day_type)
            GROUP BY day_type, action, n ORDER BY 1, 2""").fetchall():
        shares = f"{soon:20.0%}{later:18.0%}{enough:26.0%}" if action == "drop off" else ""
        print(f"{day_type + ', ' + action:22}{stops:9.0f}{bikes:8.0f}{shares}")

    world = History(db)
    world.km = world.metres / 1000 * DETOUR
    world.forecast = forecast_for_every_hour(world)
    stops = load_stops(db, world)
    taken = bikes_taken_after_refills(world, stops)
    after_van, other_days = taken.sum(axis=0)
    if other_days > 0:
        low, high = interval(taken, lambda x: x[0] / x[1])
        print(f"\nBikes taken in the three hours after a van filled an empty station: {after_van:,.0f}. On other days at the same "
              f"stations and hours: {other_days:,.0f}. That is {after_van / other_days:.0%} ({low:.0%} to {high:.0%}).")

    db.execute("""CREATE OR REPLACE TABLE van_test (rule VARCHAR, day_type VARCHAR, stops DOUBLE, moved DOUBLE,
                  won DOUBLE, lost DOUBLE, low DOUBLE, high DOUBLE, km DOUBLE)""")
    print("\nTrips per day compared with today    stops moved     won    lost   difference   95% interval   km")
    for rule in (nowhere, rule_of_thumb, with_forecast, always_the_best):
        trips, moves = replay(world, stops, rule)
        for day_type in sorted(set(kinds.values())):
            days = np.array([trips[day] for day in kinds if kinds[day] == day_type])
            here = [m for m in moves if kinds[m[0]] == day_type]
            today = sum(s[3] == "drop off" and kinds[world.day[s[1]]] == day_type for s in stops) / len(days)
            won, lost = days.mean(axis=0)
            low, high = interval(days, lambda x: (x[0] - x[1]) / len(days))
            km = sum(m[3] for m in here) / len(days)
            name = rule.__name__.replace("_", " ")
            db.execute("INSERT INTO van_test VALUES (?,?,?,?,?,?,?,?,?)", [name, day_type, today, len(here) / len(days), won, lost, low, high, km])
            print(f"{name + ', ' + day_type:34}{len(here) / len(days):6.0f} of {today:3.0f}{won:8.0f}{lost:8.0f}{won - lost:13.0f}"
                  f"{f'{low:.0f} to {high:.0f}':>15}{km:5.0f}")
    db.close()


if __name__ == "__main__":
    main(config.find_database(sys.argv[1:2] or [config.DATABASE]))
