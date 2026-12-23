"""What every station really looked like: the collected weeks as arrays, one row per snapshot and one column per station.

Used by src/check_forecast.py and src/van_stops.py. SQL is good at sums and joins, but these two follow
every station minute by minute, and that is easier and faster with arrays.
"""
import numpy as np

import config
from forecast import HOURS, distances, normal_day

PER_HOUR = 12               # snapshots per hour


class History:
    def __init__(self, db):
        self.stations, self.taken, self.returned = normal_day(db)
        self.metres = distances(self.stations)
        times, self.day, weekend, self.hour, self.minute = (np.array(column) for column in zip(*db.execute("""
            SELECT ts_utc, ts_london::DATE, isodow(ts_london) >= 6, hour, minute(ts_london) FROM snapshots ORDER BY ts_utc""").fetchall()))
        self.weekend = weekend.astype(int)
        self.row_of_time = {time: t for t, time in enumerate(times)}
        self.column_of_station = {s["station_id"]: i for i, s in enumerate(self.stations)}

        # Bikes and free docks. A closed station is not in the table, so is_open is False there.
        shape = (len(times), len(self.stations))
        self.is_open, self.bikes, self.free = np.zeros(shape, bool), np.zeros(shape, int), np.zeros(shape, int)
        seen = db.execute("""SELECT dense_rank() OVER (ORDER BY ts_utc) - 1 AS t, station_id, bikes, empty_docks
                             FROM station_state WHERE state <> 'OUT_OF_SERVICE'""").fetchnumpy()
        place = (seen["t"], np.searchsorted([s["station_id"] for s in self.stations], seen["station_id"]))
        self.is_open[place], self.bikes[place], self.free[place] = True, seen["bikes"], seen["empty_docks"]
        self.is_empty = self.is_open & (self.bikes == 0) & (self.free > 0)
        self.docks = np.maximum((self.bikes + self.free).max(axis=0), 1)            # docks that work

        # Bikes taken and returned in five minutes of a normal day, and customers in the coming three hours
        self.customers = self.taken[self.weekend, self.hour] / PER_HOUR
        self.returns = self.returned[self.weekend, self.hour] / PER_HOUR
        self.coming_customers = coming_sum(self.customers)
        self.give_up = self.share_who_give_up()
        self.lost = self.is_empty * self.customers * self.give_up                   # trips lost in every five minutes

    def share_who_give_up(self):
        """If a station has no bikes at this moment, how many of its customers give up? It depends on where the next bike is."""
        result = np.ones(self.bikes.shape)
        for station, metres in enumerate(self.metres):
            near = [i for i in np.argsort(metres) if i != station and metres[i] * config.GIVE_UP_PER_METRE < 1]
            if near:
                has_bike = self.bikes[:, near] > 0
                share = metres[near] * config.GIVE_UP_PER_METRE
                result[:, station] = np.where(has_bike.any(axis=1), share[has_bike.argmax(axis=1)], 1)
        return result


def coming_sum(values, wait=0, rows=HOURS * PER_HOUR):
    """The sum of the next rows (three hours), for every row. wait: start this many rows later."""
    total = np.vstack([np.zeros(values.shape[1]), np.cumsum(values, axis=0)])
    start = np.minimum(np.arange(len(values)) + wait, len(values))
    return total[np.minimum(start + rows, len(values))] - total[start]
