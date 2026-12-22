"""Best way to refill: a timed schedule for the vans.

    python src/refill_plan.py

For every shift the planner decides where each van picks up bikes, where it leaves them and when.
It always asks the same question: which next stop wins back the most trips per minute?
This is a greedy method. It gives a good plan quickly, not a proven optimum.

It looks at every collected day, not at an average day. Ten bikes win back trips on a day
when ten customers are turned away, and nothing on a day when the station has bikes anyway.
"""
import math
import sys

import duckdb
import numpy as np

import config

SHIFTS = {"morning": (5, 11), "midday": (11, 17), "evening": (17, 23)}
VANS = 5
CAPACITY = 20               # bikes per van
SPEED_KMH = 15              # average in London traffic
DETOUR = 1.3                # roads are longer than a straight line
MAX_KM = 3                  # a van stays in one part of the city: longer drives between two stops win nothing in the test
STOP_MINUTES = 3            # park and open the van
BIKE_MINUTES = 0.5          # load or unload one bike
EFFECT_MINUTES = 180        # count what a refill wins back in the first three hours
ENOUGH = 0.8                # bring enough bikes for four days out of five
RESERVE = 2                 # bikes always left at a station we take from
MIN_PICKUP = 5              # smaller pick-ups are not worth the stop
MIN_TRIPS = 1               # a stop must win back at least one trip on an average day
STEP = 5                    # minutes between the rows in the tables below
LATER_STARTS = (0, 30, 60, 90, 120, 150)    # minutes: sometimes it pays to wait
SHAKEN_TRIES = 4            # extra tries with small random changes. The best try is kept


class Shift:
    """Everything the planner needs to know about all stations in one shift."""

    def __init__(self, stations, turned_away, lost, spare, start, end):
        """turned_away and lost: trips per station, day and hour. spare: bikes per station and hour."""
        self.stations, self.start, self.end = stations, start, end
        self.all = np.arange(len(stations))
        self.spare = np.where(spare - RESERVE >= MIN_PICKUP, spare - RESERVE, 0)

        lat = np.radians([s["lat"] for s in stations])
        lon = np.radians([s["lon"] for s in stations])
        dy, dx = lat[:, None] - lat, (lon[:, None] - lon) * math.cos(lat.mean())
        self.km = np.hypot(dx, dy) * 6371 * DETOUR
        self.travel = self.km / SPEED_KMH * 60

        # For every fifth minute: how many bikes does a station need, and how many trips do they win back?
        docks = np.array([s["docks"] for s in stations])
        minutes = range(start, end, STEP)
        self.need = np.zeros((len(minutes), len(stations)), int)
        self.won = np.zeros((len(minutes), len(stations), CAPACITY + 1))
        hour_starts = np.arange(24) * 60
        for row, minute in enumerate(minutes):
            overlap = np.minimum(hour_starts + 60, minute + EFFECT_MINUTES) - np.maximum(hour_starts, minute)
            part = np.clip(overlap, 0, 60) / 60                       # how much of each hour the refill covers
            away, gave_up = turned_away @ part, lost @ part           # one number per station and day
            enough = np.sort(away, axis=1)[:, math.ceil(ENOUGH * away.shape[1]) - 1]
            self.need[row] = np.minimum(np.ceil(enough), docks)
            for bikes in range(1, CAPACITY + 1):
                served = np.minimum(1, bikes / np.maximum(away, 0.001))      # share of the customers who get a bike
                self.won[row, :, bikes] = (gave_up * served).mean(axis=1)    # average over the days

    def best_stop(self, position, now, load, free, noise):
        """The stop that wins back the most trips per minute, or None if nothing is worth it."""
        arrival = now + self.travel[position]
        row = np.minimum((arrival - self.start) // STEP, len(self.need) - 1).astype(int)
        bikes = np.minimum(load, self.need[row, self.all])
        won = self.won[row, self.all, bikes]
        score = won / (self.travel[position] + STOP_MINUTES + bikes * BIKE_MINUTES) * noise
        done = arrival + STOP_MINUTES + bikes * BIKE_MINUTES
        score[~free | (self.km[position] > MAX_KM) | (done > self.end) | (won < MIN_TRIPS)] = 0
        best = score.argmax()
        return (best, arrival[best], int(bikes[best]), won[best]) if score[best] > 0 else None

    def try_round(self, position, now, on_board, donor, free, noise):
        """Load at one station, then make the best stops until the van is empty."""
        km = 0.0 if position is None else self.km[position, donor]
        now += 0.0 if position is None else self.travel[position, donor]
        if now >= self.end:
            return None
        taken = min(CAPACITY - on_board, int(self.spare[donor, int(now // 60)]))
        if taken < MIN_PICKUP:
            return None
        load, total = on_board + taken, 0.0
        stops = [(now, "pick up", donor, taken, load, km, 0.0)]
        now += STOP_MINUTES + taken * BIKE_MINUTES
        position, free = donor, free.copy()
        free[donor] = False
        while load > 0:
            found = self.best_stop(position, now, load, free, noise)
            if found is None:
                break
            station, now, bikes, won = found
            load, total, free[station] = load - bikes, total + won, False
            stops.append((now, "leave", station, bikes, load, self.km[position, station], won))
            now += STOP_MINUTES + bikes * BIKE_MINUTES
            position = station
        return (total, now, stops) if total > 0 else None

    def plan_van(self, now, free, noise):
        """Repeat the best round until the shift is over."""
        position, route, total, on_board, free = None, [], 0.0, 0, free.copy()
        while now < self.end:
            donors = self.all[free & (self.spare[:, int(now // 60)] > 0)]
            if position is not None:
                donors = donors[self.km[position, donors] <= MAX_KM]
                donors = donors[np.argsort(self.travel[position, donors])[:12]]      # the closest are enough
            rounds = [self.try_round(position, now, on_board, donor, free, noise) for donor in donors]
            rounds = [r for r in rounds if r]
            if not rounds:
                now += 15           # nothing worth doing right now: wait and look again
                continue
            won, finished, stops = max(rounds, key=lambda r: r[0] / (r[1] - now))
            route, total = route + stops, total + won
            for stop in stops:
                free[stop[2]] = False
            now, position, on_board = finished, stops[-1][2], stops[-1][4]
        return total, route, free

    def plan(self, area="", vans=VANS):
        """One route per van. Van 1 gets the best route, van 2 the best of what is left, and so on."""
        free = np.array([not area or s["borough"] == area for s in self.stations])
        routes = []
        for van in range(vans):
            random = np.random.default_rng(van)
            attempts = [self.plan_van(self.start + later, free, 1.0) for later in LATER_STARTS]
            attempts += [self.plan_van(self.start, free, random.uniform(0.6, 1.4, len(free))) for _ in range(SHAKEN_TRIES)]
            total, route, free_after = max(attempts, key=lambda a: a[0])
            if total == 0:
                break
            routes.append(route)
            free = free_after
        return routes


def load_shifts(db, day_type, prefix=""):
    """Read the summary tables and prepare the three shifts of a weekday or a weekend day.
    With prefix="seen_" the days come from the tables that src/check_plan.py makes."""
    names = ["station_id", "name", "borough", "lat", "lon", "docks"]
    stations = [dict(zip(names, row)) for row in
                db.execute(f"SELECT {', '.join(names)} FROM station_summary ORDER BY station_id").fetchall()]
    days = [row[0] for row in db.execute(f"SELECT day FROM {prefix}days WHERE day_type = ? ORDER BY day", [day_type]).fetchall()]
    if not days:
        return {}
    station_row = {s["station_id"]: i for i, s in enumerate(stations)}
    day_row = {day: i for i, day in enumerate(days)}

    turned_away = np.zeros((len(stations), len(days), 24))
    lost = np.zeros_like(turned_away)
    for station_id, day, hour, away, gave_up in db.execute(
            f"SELECT station_id, day, hour, round(turned_away, 6), round(lost_trips, 6) "     # rounded, so the last
            f"FROM {prefix}lost_day WHERE day_type = ?", [day_type]).fetchall():              # digit cannot change the plan
        turned_away[station_row[station_id], day_row[day], hour] = away
        lost[station_row[station_id], day_row[day], hour] = gave_up
    spare = np.zeros((len(stations), 24), int)
    for station_id, hour, bikes in db.execute(
            f"SELECT station_id, hour, bikes FROM {prefix}spare_bikes WHERE day_type = ?", [day_type]).fetchall():
        spare[station_row[station_id], hour] = bikes
    return {name: Shift(stations, turned_away, lost, spare, first * 60, last * 60) for name, (first, last) in SHIFTS.items()}


def build(database):
    """Plan every shift, for all of London and for each area, and save it as a table."""
    db = duckdb.connect(database)
    areas = [""] + [r[0] for r in db.execute("SELECT borough FROM borough_summary ORDER BY borough").fetchall()]
    rows = []
    for day_type in ("weekday", "weekend"):
        for name, shift in load_shifts(db, day_type).items():
            for area in areas:
                for van, route in enumerate(shift.plan(area), start=1):
                    for stop, (minute, action, station, bikes, load, km, won) in enumerate(route, start=1):
                        s = shift.stations[station]
                        rows.append((day_type, name, area, van, stop, round(minute), action, s["station_id"], s["name"],
                                     bikes, load, round(float(km), 2), round(float(won), 2)))
    db.execute("""CREATE OR REPLACE TABLE refill_plan (
        day_type VARCHAR, shift VARCHAR, area VARCHAR, van INTEGER, stop INTEGER, minute INTEGER, action VARCHAR,
        station_id INTEGER, name VARCHAR, bikes INTEGER, on_board INTEGER, km DOUBLE, trips_won DOUBLE)""")
    if rows:
        db.executemany("INSERT INTO refill_plan VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    print(f"{len(rows):,} stops planned")
    db.close()


if __name__ == "__main__":
    build(config.find_database(sys.argv[1:2] or [config.DATABASE]))
