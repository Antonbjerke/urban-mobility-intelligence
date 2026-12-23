"""What do TfL's own vans do today, and would other stops be better?

    python src/van_stops.py

1. sql/05_van_stops.sql finds the stops in the collected data, because a van moves many bikes at once.
2. When a van fills an empty station, do the customers come? Compared with other days at the same station and hour.
3. The collected weeks are played again with other decisions. What if the vans had stayed at home?
   What if they had followed the forecast in src/forecast.py?

It needs the full database, with every snapshot. The results are saved in van_stops and van_test.
"""
import math
import sys
from datetime import datetime

import duckdb
import numpy as np

import config
from build_database import read_sql
from forecast import HOURS, coming_hours, corrected, look_ahead
from history import PER_HOUR, History
from refill_plan import DETOUR, SPEED_KMH

ENOUGH = 10                 # a station with this many bikes does not need more right now
MAX_KM = 2                  # how far a van drives on, by road
ARRIVAL = 2                 # snapshots before the first jump: what a driver could have known


def false_alarms(db):
    """How many groups of customers still look like a van that leaves bikes? The same rule on last year's journeys, which
    have no vans in them. Every day is compared with the record of the other days. Returns a number per day."""
    return dict(db.execute("""
        WITH days AS (
            SELECT station_id, slot::DATE AS day, MAX(bikes) AS most FROM customer_jumps
            WHERE slot::DATE <= (SELECT MAX(start_time)::DATE FROM trips) GROUP BY ALL
        ),
        compared AS (
            SELECT *, MAX(most) OVER (PARTITION BY station_id ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
                                      EXCLUDE CURRENT ROW) AS other_days
            FROM days
        )
        SELECT CASE WHEN isodow(day) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type,
               COUNT(*) FILTER (most >= 5 AND most > COALESCE(other_days, 0)) / COUNT(DISTINCT day)
        FROM compared GROUP BY 1 ORDER BY 1""").fetchall())


def load_stops(db, world):
    """The van stops as rows and columns in the history: (started, finished, station, action, bikes, bikes before)."""
    return [(world.row_of_time[started], world.row_of_time[finished], world.column_of_station[station_id], action, bikes, before)
            for station_id, action, started, finished, bikes, before in db.execute("""
                SELECT station_id, action, started, finished, bikes, bikes_before FROM van_stops
                ORDER BY started, station_id""").fetchall() if station_id in world.column_of_station]


def forecast_for_every_hour(world):
    """Customers who will find the station empty in the next three hours, for every number of bikes it can have.
    Made in the middle of each hour. Any Wednesday and any Saturday will do."""
    result = {}
    for weekend, date in ((0, 2), (1, 5)):
        for hour in range(24):
            now = datetime(2026, 12, date, hour, 30)
            hours = (coming_hours(normal, now, HOURS) for normal in (world.taken, world.returned))
            result[weekend, hour] = corrected(look_ahead(*hours, world.docks)[1])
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


# ---- Three ways to decide. now: bikes at every station when the van arrives.

def stay_at_home(world, t, station, load, now):
    """What if there were no vans? No bikes are left and none are collected."""
    return None


def ten_bikes_already(world, t, station, load, now):
    """Ten bikes already? Drive on if the forecast says that the bikes win back more trips at a station nearby."""
    return follow_the_forecast(world, t, station, load, now) if now[station] >= ENOUGH else station


def follow_the_forecast(world, t, station, load, now):
    """Ten bikes or not: go to the station within reach where the forecast says that the bikes win back most trips."""
    room = np.minimum(world.bikes[t] + world.free[t], world.docks)
    after = np.minimum(now + load, np.maximum(room, now))
    customers, rows = world.forecast[world.weekend[t], world.hour[t]], np.arange(len(now))
    won = (customers[rows, now] - customers[rows, after]) * world.give_up[t]
    won[(world.km[station] > MAX_KM) | ~world.is_open[t]] = 0
    return won.argmax() if won.max() > won[station] else station


def replay(world, stops, choose, strict=False):
    """Play the collected weeks again, but let choose() decide where the bikes go.
    Returns the trips won and lost per day compared with what really happened, and every stop that was moved.

    When a station was full in reality, customers had to leave their bikes somewhere else. If bikes are missing there in
    the replay, there is room. Do those customers come? Nobody knows, so there are two answers: with strict they do not."""
    vans = {}
    for started, finished, station, action, load, _ in stops:
        vans.setdefault(started, []).append((finished, station, action, load))

    extra = np.zeros(len(world.stations))       # bikes more (+) or fewer (-) than the station really had
    trips = {day: np.zeros(2) for day in world.day}
    moves, changes = [], []                     # changes: (row, station, bikes) that are on their way
    for t in range(len(world.bikes)):
        bikes, free, is_open, customers = world.bikes[t], world.free[t], world.is_open[t], world.customers[t]
        for finished, station, action, load in vans.get(t, []):
            if choose is stay_at_home:
                changes.append((finished, station, load if action == "pick up" else -load))
                continue
            # A van takes extra bikes with it. Where bikes are missing it collects fewer, but it never leaves more.
            extra[station] = min(extra[station] + (load if action == "pick up" else 0), 0)
            if action == "drop off":
                arrival = max(t - ARRIVAL, 0)
                now = world.bikes[arrival] + extra
                for _, other, coming in changes:
                    now[other] += coming
                now = np.clip(np.round(now), 0, world.docks).astype(int)
                new = choose(world, arrival, station, load, now)
                if new != station:
                    room = min(world.bikes[arrival, new] + world.free[arrival, new], world.docks[new]) - now[new]
                    leave = min(load, max(room, 0))
                    minutes = world.km[station, new] / SPEED_KMH * 60
                    changes += [(finished, station, -leave), (t + max(1, math.ceil(minutes / 5)), new, leave)]
                    moves.append((world.day[t], station, int(new), world.km[station, new]))
        for change in [c for c in changes if c[0] <= t]:
            extra[change[1]] += change[2]
            changes.remove(change)

        # Nobody can take a bike that is not there, or leave one without a free dock.
        extra = np.where(is_open, np.clip(extra, -bikes, free), extra)
        # Extra bikes: customers who found the station empty get one now.
        served = np.where(world.is_empty[t], np.clip(extra, 0, customers), 0)
        # Missing bikes: customers who got one of the last bikes find the station empty now.
        turned_away = np.where(is_open & (bikes > 0) & (bikes + extra <= 0), customers, 0)
        trips[world.day[t]] += served @ world.give_up[t], turned_away @ world.give_up[t]
        extra -= served
        if not strict:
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

    print("Per day                   stops   bikes   needed within a day   ten bikes there already")
    for day_type, action, stops, bikes, needed, enough in db.execute(f"""
            SELECT day_type, action, COUNT(*) / n, SUM(bikes) / n, SUM(needed) / SUM(bikes),
                   AVG(CASE WHEN bikes_before >= {ENOUGH} THEN 1.0 ELSE 0 END)
            FROM van_stops JOIN (SELECT day_type, COUNT(*) AS n FROM days GROUP BY 1) USING (day_type)
            GROUP BY day_type, action, n ORDER BY 1, 2""").fetchall():
        shares = f"{needed:22.0%}{enough:26.0%}" if action == "drop off" else ""
        print(f"{day_type + ', ' + action:22}{stops:9.0f}{bikes:8.0f}{shares}")

    alarms = false_alarms(db)
    print("Drop-offs that are probably groups of customers: "
          + ", ".join(f"{number:.0f} a {day_type}" for day_type, number in alarms.items()) + ".")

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

    db.execute("""CREATE OR REPLACE TABLE van_test (rule VARCHAR, day_type VARCHAR, stops DOUBLE, moved DOUBLE, km DOUBLE,
                  strict BOOLEAN, trips DOUBLE, low DOUBLE, high DOUBLE)""")
    print("\nTrips a day compared with today          stops moved     km     trips (95% interval)     if counted strictly")
    for rule in (stay_at_home, ten_bikes_already, follow_the_forecast):
        name = rule.__name__.replace("_", " ")
        played = {strict: replay(world, stops, rule, strict) for strict in (False, True)}
        for day_type in sorted(set(kinds.values())):
            days = [day for day in kinds if kinds[day] == day_type]
            today = sum(s[3] == "drop off" and world.day[s[0]] in days for s in stops) / len(days)
            line = ""
            for strict, (trips, moves) in played.items():
                here = [m for m in moves if m[0] in days]
                km = sum(m[3] for m in here) / len(days)
                per_day = np.array([trips[day] for day in days])
                gain = (per_day[:, 0] - per_day[:, 1]).mean()
                low, high = interval(per_day, lambda x: (x[0] - x[1]) / len(days))
                db.execute("INSERT INTO van_test VALUES (?,?,?,?,?,?,?,?,?)",
                           [name, day_type, today, len(here) / len(days), km, strict, gain, low, high])
                if not strict:
                    line = f"{len(here) / len(days):6.0f} of {today:3.0f}{km:7.0f}"
                line += f"{gain:9.0f} {f'({low:.0f} to {high:.0f})':17}"
            print(f"{name + ', ' + day_type:38}{line}")
    db.close()


if __name__ == "__main__":
    main(config.find_database(sys.argv[1:2] or [config.DATABASE]))
