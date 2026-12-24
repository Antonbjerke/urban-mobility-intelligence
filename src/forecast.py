"""Which stations will run out of bikes in the next hours?

    python src/forecast.py          # reads TfL's live feed and prints where bikes are needed most

The forecast needs two things: how many bikes a station has right now, and how many bikes are normally taken
and returned there at this time of the day (last year's journeys).

It works backwards from the end, one small step at a time. Banks price options with the same idea.
At the end the answer is known. One step earlier the answer is the average of what can happen in that step:
a customer takes a bike, a bike is returned, or nothing happens.

One number is learned from the collected weeks. A station that still has bikes runs out less often than this says,
because it often has a quieter day than the average one. src/check_forecast.py measures how much less often.
"""
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
import requests

import collector
import config
from refill_plan import CAPACITY

STEPS_PER_HOUR = 240        # 15 seconds: so short that two customers almost never come in the same step
HOURS = 3                   # how far ahead customers are counted, the same as in the refill plan
TURNED_AWAY = 1             # bring bikes until fewer than one customer is expected to find the station empty
STILL_HAS_BIKES = 0.7       # a station that has bikes runs out 0.7 times as often as calculated


def step_back(after, customer, back, full, at_empty=0):
    """One step earlier: the average of what can happen in the step, for every number of bikes."""
    one_less = np.hstack([after[:, :1] + at_empty, after[:, :-1]])                  # with 0 bikes the customer finds none
    one_more = np.where(full, after, np.hstack([after[:, 1:], after[:, -1:]]))      # with no free dock it goes elsewhere
    return after + customer * (one_less - after) + back * (one_more - after)


def look_ahead(taken, returned, docks):
    """taken, returned: bikes per hour, one row for every coming hour and one column per station.

    Returns two tables with one row per station and one column for every number of bikes it can have now:
    the chance that it is empty at the end, and how many customers will have found it empty on the way."""
    bikes = np.arange(docks.max() + 1)
    full = bikes >= docks[:, None]
    empty = np.tile(bikes == 0, (len(docks), 1)).astype(float)
    customers = np.zeros_like(empty)
    for hour in reversed(range(len(taken))):
        customer, back = taken[hour][:, None] / STEPS_PER_HOUR, returned[hour][:, None] / STEPS_PER_HOUR
        for _ in range(STEPS_PER_HOUR):
            empty = step_back(empty, customer, back, full)
            customers = step_back(customers, customer, back, full, at_empty=1)
    return empty, customers


def corrected(table):
    """What the collected weeks have taught us. The first column is a station with no bikes: there the calculation is right."""
    return np.hstack([table[:, :1], table[:, 1:] * STILL_HAS_BIKES])


def normal_day(db):
    """The stations, and bikes taken and returned per hour on a normal day: [weekend, hour, station]."""
    names = ["station_id", "name", "borough", "lat", "lon", "docks"]
    stations = [dict(zip(names, row)) for row in
                db.execute(f"SELECT {', '.join(names)} FROM station_summary ORDER BY station_id").fetchall()]
    row_of = {s["station_id"]: i for i, s in enumerate(stations)}
    taken, returned = np.zeros((2, 24, len(stations))), np.zeros((2, 24, len(stations)))
    for station_id, day_type, hour, trips_out, trips_in in db.execute(
            "SELECT station_id, day_type, hour, trips_out, trips_in FROM lost_hour").fetchall():
        if station_id in row_of:
            place = (int(day_type == "weekend"), hour, row_of[station_id])
            taken[place], returned[place] = trips_out, trips_in
    return stations, taken, returned


def coming_hours(normal, now, hours):
    """The next hours, counted from this minute. At 16:45 the next hour is one quarter of 16 and three quarters of 17."""
    clock = [now + timedelta(hours=k) for k in range(hours + 1)]
    whole = np.array([normal[int(t.weekday() >= 5), t.hour] for t in clock])
    part = now.minute / 60
    return whole[:-1] * (1 - part) + whole[1:] * part


def distances(stations):
    """Metres between all stations, in a straight line."""
    lat, lon = (np.radians([s[key] for s in stations]) for key in ("lat", "lon"))
    return 6371000 * np.hypot(lat[:, None] - lat, (lon[:, None] - lon) * np.cos(lat.mean()))


def share_who_give_up(metres, bikes):
    """The further away the next bike is, the more customers give up. The same rule as in sql/04_summary.sql."""
    to_a_bike = np.where((bikes > 0) & (metres > 0), metres, np.inf).min(axis=1)
    return np.minimum(1, to_a_bike * config.GIVE_UP_PER_METRE)


def go_first(stations, bikes, free, taken, returned, now):
    """Every station that will turn customers away in the next hours, the most lost trips first."""
    docks = np.maximum(bikes + free, 1)                 # docks that work right now
    chance = corrected(look_ahead(coming_hours(taken, now, 1), coming_hours(returned, now, 1), docks)[0])
    customers = corrected(look_ahead(coming_hours(taken, now, HOURS), coming_hours(returned, now, HOURS), docks)[1])
    give_up = share_who_give_up(distances(stations), bikes)
    result = []
    for i, station in enumerate(stations):
        find_none = customers[i, bikes[i]:docks[i] + 1]                 # with 0, 1, 2 ... extra bikes
        enough = np.argmax(find_none < TURNED_AWAY) if find_none.min() < TURNED_AWAY else len(find_none) - 1
        result.append({**station, "bikes": int(bikes[i]), "empty_in_an_hour": chance[i, bikes[i]],
                       "customers": find_none[0], "lost": find_none[0] * give_up[i], "bring": int(min(enough, CAPACITY))})
    return sorted((r for r in result if r["bring"] > 0), key=lambda r: -r["lost"])


def read_live():
    """What every station looks like right now. Uses the same checks as the collector."""
    answer = requests.get("https://api.tfl.gov.uk/BikePoint", timeout=30)
    answer.raise_for_status()
    feed = answer.json()
    if collector.data_age_minutes(feed) > collector.MAX_DATA_AGE_MINUTES:
        raise SystemExit("TfL's feed is not being updated right now, so there is no forecast.")
    return {int(s["id"].replace("BikePoints_", "")): collector.clean_station(s) for s in feed}


def main(database):
    with duckdb.connect(database, read_only=True) as db:
        stations, taken, returned = normal_day(db)
    live = {number: s for number, s in read_live().items() if s["bikes"] + s["empty_docks"] > 0}      # 0 and 0 is closed
    here = [i for i, s in enumerate(stations) if s["station_id"] in live]
    stations = [stations[i] for i in here]
    bikes, free = (np.array([live[s["station_id"]][key] for s in stations]) for key in ("bikes", "empty_docks"))
    now = datetime.now(ZoneInfo("Europe/London"))
    ranked = go_first(stations, bikes, free, taken[:, :, here], returned[:, :, here], now)

    print(f"London, {now:%A %H:%M}. {((bikes == 0) & (free > 0)).sum()} stations are empty now.\n")
    if not ranked:                                          # at night, when almost nobody comes
        print(f"No station needs more bikes in the next {HOURS} hours.")
        return
    print(f"  Bikes   Empty in   Customers who find\n    now    an hour   it empty in {HOURS} hours   Bring")
    for row in ranked[:10]:
        print(f"{row['bikes']:7}{row['empty_in_an_hour']:11.0%}{row['customers']:21.0f}{row['bring']:8}   {row['name']}")


if __name__ == "__main__":
    main(config.find_database(sys.argv[1:2] or None))
