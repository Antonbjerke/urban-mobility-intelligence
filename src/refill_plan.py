"""Best way to refill: a timed schedule for the vans.

    python src/refill_plan.py

For every shift the planner decides where each van picks up bikes, where it leaves them,
and when. It always asks the same question: which next round wins back the most money
per minute? This is a greedy method. It gives a good plan quickly, not a proven optimum.
"""
import math
import random
import sys

import duckdb

import config
from boroughs import distance_km

SHIFTS = {"morning": (5, 11), "midday": (11, 17), "evening": (17, 23)}
VANS = 5
CAPACITY = 20               # bikes per van
SPEED_KMH = 15              # average in London traffic
DETOUR = 1.3                # roads are longer than a straight line
STOP_MINUTES = 3            # park and open the van
BIKE_MINUTES = 0.5          # load or unload one bike
EFFECT_HOURS = 3            # how long a refill helps
FULL_ENOUGH = 0.15          # take bikes where the station is full at least this share of the hour
MIN_SAVING = 1.50           # skip stops worth less than this (GBP)
LATER_STARTS = (0, 30, 60, 90, 120, 150)    # minutes: sometimes it pays to wait
SHAKEN_TRIES = 4            # extra tries with small random changes. The best try is kept


class Station:
    """One station with 24 hourly values for one day type."""

    def __init__(self, station_id, name, borough, lat, lon, docks):
        self.station_id, self.name, self.borough = station_id, name, borough
        self.lat, self.lon, self.docks = lat, lon, docks
        self.empty, self.full = [0.0] * 24, [0.0] * 24
        self.trips, self.pounds = [0.0] * 24, [0.0] * 24      # lost per hour, average day
        self.known_needs = {}                                 # answers already worked out

    def need(self, minute):
        minute = round(minute)
        if minute not in self.known_needs:
            self.known_needs[minute] = self.work_out_need(minute)
        return self.known_needs[minute]

    def work_out_need(self, minute):
        """What a refill at this time is worth: (bikes needed, pounds saved if all are brought).

        The averages mix good and bad days. If the station is empty on every third day,
        a bad day loses three times the average, so three times as many bikes are needed.
        """
        trips = pounds = bad_days = 0.0
        end = min(minute + EFFECT_HOURS * 60, 24 * 60)
        while minute < end:
            hour = int(minute // 60)
            part = min(end, (hour + 1) * 60) - minute
            trips += self.trips[hour] * part / 60
            pounds += self.pounds[hour] * part / 60
            bad_days = max(bad_days, self.empty[hour])
            minute += part
        if bad_days == 0 or trips == 0:
            return 0, 0.0
        return min(math.ceil(trips / bad_days), self.docks), pounds * min(1, self.docks / (trips / bad_days))

    def saving(self, minute, bikes):
        needed, pounds = self.need(minute)
        return pounds * min(1, bikes / needed) if needed else 0.0

    def spare(self, minute):
        """Bikes that can be taken: half the docks, if the station is often full now
        and does not need them itself in the next hours."""
        often_full = self.full[int(minute // 60) % 24] >= FULL_ENOUGH
        needs_them = self.need(minute)[1] >= MIN_SAVING
        return self.docks // 2 if often_full and not needs_them else 0


def drive(a, b):
    """(km, minutes) between two stations. No start point means the van begins there."""
    if a is None or a is b:
        return 0.0, 0.0
    km = distance_km(a.lat, a.lon, b.lat, b.lon) * DETOUR
    return km, km / SPEED_KMH * 60


def try_round(position, minute, end, on_board, donor, stations, visited, noise):
    """Load at one station, then keep choosing the stop with the most pounds per minute."""
    km, travel = drive(position, donor)
    minute += travel
    if minute >= end:
        return None
    taken = min(CAPACITY - on_board, donor.spare(minute))
    if taken < 5:
        return None
    load = on_board + taken
    stops = [(minute, "pick up", donor, taken, load, km, 0.0)]
    minute += STOP_MINUTES + taken * BIKE_MINUTES
    position, total, used = donor, 0.0, {donor.station_id}

    while load > 0:
        best = None
        for station in stations:
            if station.station_id in visited or station.station_id in used:
                continue
            km, travel = drive(position, station)
            arrival = minute + travel
            if arrival >= end:
                continue
            needed, _ = station.need(arrival)
            bikes = min(load, needed)
            saving = station.saving(arrival, bikes)
            if saving < MIN_SAVING:
                continue
            score = saving / (travel + STOP_MINUTES + bikes * BIKE_MINUTES) * (1 + noise())
            if best is None or score > best[0]:
                best = (score, arrival, station, bikes, km, saving)
        if best is None:
            break
        _, arrival, station, bikes, km, saving = best
        load -= bikes
        total += saving
        stops.append((arrival, "leave", station, bikes, load, km, saving))
        used.add(station.station_id)
        minute = arrival + STOP_MINUTES + bikes * BIKE_MINUTES
        position = station
    return (total, minute, stops) if total > 0 else None


def plan_van(stations, start, end, visited, noise):
    """Repeat the best round until the shift is over."""
    position, minute, route, total, on_board = None, start, [], 0.0, 0
    visited = set(visited)
    while minute < end:
        donors = [s for s in stations if s.station_id not in visited and s.spare(minute) >= 5]
        if position is not None:
            donors = sorted(donors, key=lambda s: drive(position, s)[0])[:12]
        rounds = [try_round(position, minute, end, on_board, d, stations, visited, noise) for d in donors]
        rounds = [r for r in rounds if r]
        if not rounds:
            minute += 15            # nothing worth doing right now: wait and look again
            continue
        saved, finished, stops = max(rounds, key=lambda r: r[0] / (r[1] - minute))
        route += stops
        total += saved
        visited |= {stop[2].station_id for stop in stops}
        minute, position, on_board = finished, stops[-1][2], stops[-1][4]
    return total, route, visited


def make_plan(stations, shift, vans=VANS):
    """One route per van. Van 1 gets the best route, van 2 the best of what is left, and so on."""
    start, end = (hour * 60 for hour in SHIFTS[shift])
    # Only stations that matter in this shift, so the search stays fast.
    useful = [s for s in stations
              if any(s.need(m)[1] >= MIN_SAVING for m in range(start, end, 60))
              or any(s.spare(m) for m in range(start, end, 60))]
    visited, routes = set(), []
    for van in range(1, vans + 1):
        rng = random.Random(van)
        attempts = []
        for delay in LATER_STARTS:
            attempts.append(plan_van(useful, start + delay, end, visited, lambda: 0))
        for _ in range(SHAKEN_TRIES):
            attempts.append(plan_van(useful, start, end, visited, lambda: rng.uniform(-0.4, 0.4)))
        total, route, visited_after = max(attempts, key=lambda a: a[0])
        if total == 0:
            break
        visited = visited_after
        routes.append(route)
    return routes


def load_stations(db, day_type):
    stations = {}
    for row in db.execute("SELECT station_id, name, borough, lat, lon, docks FROM station_summary").fetchall():
        stations[row[0]] = Station(*row)
    for station_id, hour, empty, full, trips, pounds in db.execute(
            "SELECT station_id, hour, empty_share, full_share, lost_trips_max, lost_gbp_max "
            "FROM lost_hour WHERE day_type = ?", [day_type]).fetchall():
        s = stations[station_id]
        s.empty[hour], s.full[hour], s.trips[hour], s.pounds[hour] = empty, full, trips, pounds
    return list(stations.values())


def build(database):
    """Plan every shift, for all of London and for each area, and save it as a table."""
    db = duckdb.connect(database)
    areas = [""] + [r[0] for r in db.execute("SELECT borough FROM borough_summary ORDER BY borough").fetchall()]
    rows = []
    for day_type in ("weekday", "weekend"):
        stations = load_stations(db, day_type)
        for shift in SHIFTS:
            for area in areas:
                chosen = [s for s in stations if not area or s.borough == area]
                for van, route in enumerate(make_plan(chosen, shift), start=1):
                    for stop, (minute, action, s, bikes, load, km, saving) in enumerate(route, start=1):
                        rows.append((day_type, shift, area, van, stop, round(minute), action, s.station_id,
                                     s.name, bikes, load, round(km, 2), round(saving, 2)))
    db.execute("""CREATE OR REPLACE TABLE refill_plan (
        day_type VARCHAR, shift VARCHAR, area VARCHAR, van INTEGER, stop INTEGER, minute INTEGER, action VARCHAR,
        station_id INTEGER, name VARCHAR, bikes INTEGER, on_board INTEGER, km DOUBLE, saves_gbp DOUBLE)""")
    if rows:
        db.executemany("INSERT INTO refill_plan VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    print(f"{len(rows):,} stops planned")
    db.close()


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else config.DATABASE)
