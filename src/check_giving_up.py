"""Do customers go on to another station when theirs is empty? Measured in the collected data.

    python src/check_giving_up.py

The estimate of lost trips rests on a study from Paris. This asks our own data the same question. If customers go on,
the stations around must lend out more bikes while a station is empty. For every moment a station A is empty:

    extra bikes = bikes that leave another station B in the next five minutes
                  - what normally leaves B in the same hour and day type, when no station near it is empty
    share who went on = extra bikes / customers who normally come to A in five minutes

Nobody knows which station a customer goes on to, so there are two answers:
  * nearest: B is the nearest station that has a bike. Too low if some customers choose another one
  * around:  all stations within 515 metres that have a bike. On a busy day they all lend out more anyway,
             so the same is measured at stations 700 to 1,200 metres away, too far to walk to, and subtracted

Only moments when A is the only empty station nearby are used. Otherwise B also gets other stations' customers.

Four things show if the answer can be trusted:
  * time:  the extra bikes should start when A becomes empty, not before
  * place: the closer a station is to A, the more extra bikes it should lend out
  * busy:  when A loses bikes just as fast but does not run out, there should be no extra bikes.
           Otherwise the whole area is just busy
  * demo:  python src/check_giving_up.py data/demo.duckdb should give about 0%. The demo replays old journeys,
           so nobody in it can react to an empty station

Decided before the answer was known: if the Paris rate is between the two answers, or within 15 percentage points of
one of them, it stays. Otherwise the estimate of lost trips has to use our own answer, the one closest to the Paris rate.

Last, it asks how large a trial with signs has to be before it can show that the signs help.

It needs the full database, with every snapshot.
"""
import sys

import duckdb
import numpy as np

import config

WALK = 515                  # metres: beyond this the estimate assumes that everyone gives up
FAR = (700, 1200)           # metres: too far to walk to
MIN_CUSTOMERS = 2           # only hours when at least two customers normally come to A
BIKES_LEFT = 5              # with this many bikes, nobody has a reason to go to another station
MARGIN = 0.15               # how far the Paris rate may be from our own answers
SIGN = 300                  # metres: a sign only helps if there is a bike this close
CLEAR = 2.8                 # a difference this many standard deviations large is found 4 times out of 5,
                            # and chance fools us 1 time out of 20
SEEN = 0.81                 # share of all journeys that can be seen as bikes leaving between two snapshots.
                            # Measured on the demo data, which replays real journeys
EMPTY = "minutes > 0"                           # minutes since A became empty, negative: until it does
BEFORE = "minutes BETWEEN -30 AND -1"
AFTER = "minutes BETWEEN 1 AND 30"
AS_BUSY = f"bikes >= {BIKES_LEFT} AND fell >= 1 AND COALESCE(minutes, -9999) < -30"      # A loses bikes, but does not run out
WENT_ON = "around - far_away"


def prepare(db):
    """One row per moment when a station A is empty, will be within half an hour, or is busy with bikes left."""
    db.execute("""
        CREATE OR REPLACE TEMP TABLE steps AS       -- from one snapshot to the next
        SELECT station_id, ts_utc, ts_london::DATE AS day, day_type, hour, state, bikes,
               bikes - LEAD(bikes) OVER w AS bikes_out,        -- out minus in
               date_diff('minute', ts_utc, LEAD(ts_utc) OVER w) AS minutes_to_next,
               CASE WHEN state = 'EMPTY'
                    THEN COALESCE(date_diff('minute', MAX(ts_utc) FILTER (state <> 'EMPTY') OVER so_far, ts_utc), 9999)
                    ELSE date_diff('minute', MIN(ts_utc) FILTER (state = 'EMPTY') OVER from_now, ts_utc) END AS minutes
        FROM station_state
        WINDOW w AS (PARTITION BY station_id ORDER BY ts_utc),
               so_far AS (PARTITION BY station_id ORDER BY ts_utc ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
               from_now AS (PARTITION BY station_id ORDER BY ts_utc ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING)""")
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE pairs AS
        SELECT * FROM (
            SELECT a.station_id AS a, b.station_id AS b,
                   111195 * sqrt(power(a.lat - b.lat, 2) + power((a.lon - b.lon) * cos(radians(a.lat)), 2)) AS metres
            FROM open_stations a JOIN open_stations b ON a.station_id <> b.station_id)
        WHERE metres <= {FAR[1]}""")
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE empty_near AS  -- how many empty stations are there near B?
        SELECT p.b AS station_id, x.ts_utc, COUNT(*) AS empties
        FROM steps x
        JOIN demand_hour d USING (station_id, day_type, hour)
        JOIN pairs p ON p.a = x.station_id AND p.metres <= {WALK}
        WHERE x.state = 'EMPTY' AND d.trips_out >= 1
        GROUP BY ALL""")
    db.execute("""DELETE FROM steps WHERE minutes_to_next IS NULL OR minutes_to_next > 7 OR state = 'OUT_OF_SERVICE'
                  OR abs(bikes_out) > 4""")         # more than four at once is a van
    db.execute("""
        CREATE OR REPLACE TEMP TABLE extra AS       -- bikes out of B, compared with normal
        WITH b AS (
            SELECT s.*, COALESCE(empties, 0) AS empties FROM steps s LEFT JOIN empty_near USING (station_id, ts_utc) WHERE bikes > 0
        ),
        normal AS (
            SELECT station_id, day_type, hour, AVG(bikes_out) AS bikes_out FROM b WHERE empties = 0 GROUP BY ALL
        )
        SELECT b.station_id, b.ts_utc, b.empties, b.bikes_out - normal.bikes_out AS extra
        FROM b JOIN normal USING (station_id, day_type, hour)""")
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE others AS      -- every station B with a bike, near A or far away
        WITH x AS (
            SELECT *, SUM(bikes_out) OVER (PARTITION BY station_id ORDER BY ts_utc RANGE BETWEEN
                       INTERVAL 30 MINUTES PRECEDING AND INTERVAL 1 MINUTE PRECEDING) AS fell   -- lost in the last half hour
            FROM steps
        )
        SELECT p.a, x.ts_utc, x.day, x.day_type, x.hour, x.minutes, x.bikes, x.fell,
               d.trips_out / 12 AS customers, p.metres, e.extra,
               e.empties - (x.state = 'EMPTY' AND p.metres <= {WALK})::INT AS other_empties     -- not counting A itself
        FROM x
        JOIN demand_hour d USING (station_id, day_type, hour)
        JOIN pairs p ON p.a = x.station_id
        JOIN extra e ON e.station_id = p.b AND e.ts_utc = x.ts_utc
        WHERE d.trips_out >= {MIN_CUSTOMERS} AND (x.minutes >= -30 OR {AS_BUSY})""")
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE moments AS
        SELECT a, ts_utc, day, day_type, hour, minutes, bikes, LEAST(fell, 6) AS fell, customers,
               MIN(metres) AS metres,                                   -- to the nearest station with a bike
               arg_min(extra, metres) AS nearest,
               COUNT(*) FILTER (metres <= {WALK}) AS stations,
               SUM(extra) FILTER (metres <= {WALK}) AS around,
               COUNT(*) FILTER (metres <= {WALK})                       -- as many far away as around
                   * AVG(extra) FILTER (metres BETWEEN {FAR[0]} AND {FAR[1]} AND other_empties = 0) AS far_away
        FROM others
        GROUP BY ALL
        HAVING MIN(metres) <= {WALK} AND MAX(other_empties) FILTER (metres <= {WALK}) <= 0 AND far_away IS NOT NULL""")
    db.execute(f"""
        CREATE OR REPLACE TEMP TABLE as_busy AS     -- weighted: the same hours and the same number of lost bikes as when A runs out
        WITH weights AS (
            SELECT day_type, hour, fell, SUM(customers) FILTER ({AFTER}) / SUM(customers) FILTER ({AS_BUSY}) AS weight
            FROM moments GROUP BY ALL
        )
        SELECT day, around * weight AS around, far_away * weight AS far_away, customers * weight AS customers
        FROM moments JOIN weights USING (day_type, hour, fell)
        WHERE {AS_BUSY} AND weight > 0""")


def share(db, what=WENT_ON, when=EMPTY, demand=1.0, table="moments"):
    """Extra bikes divided by the customers of A. demand: customers now, compared with last year."""
    answer = db.execute(f"SELECT SUM({what}) / SUM(customers) FROM {table} WHERE {when}").fetchone()[0]
    return (answer or 0.0) / demand


def interval(db, what=WENT_ON, when=EMPTY, demand=1.0, table="moments"):
    """95% interval: the same calculation on days drawn at random from the days we have."""
    days = np.array(db.execute(f"SELECT SUM({what}), SUM(customers) FROM {table} WHERE {when} GROUP BY day ORDER BY day").fetchall())
    drawn = days[np.random.default_rng(1).integers(0, len(days), (5000, len(days)))].sum(axis=1)
    return np.quantile(drawn[:, 0] / drawn[:, 1] / demand, [0.025, 0.975])


def demand_now(db):
    """Bikes seen leaving, compared with last year's journeys. 1.0 means as many customers as last year."""
    seen, journeys = db.execute("""
        SELECT SUM(bikes_out) FILTER (bikes_out > 0), SUM(trips_out / 12)
        FROM steps JOIN demand_hour USING (station_id, day_type, hour)""").fetchone()
    return seen / journeys / SEEN


def paris_rate(db, when=EMPTY):
    """The share who go on that the estimate assumes, for the same customers."""
    return db.execute(f"""SELECT 1 - SUM(metres * customers) / SUM(customers) * {config.GIVE_UP_PER_METRE}
                          FROM moments WHERE {when}""").fetchone()[0]


def paris_rate_stays(paris, nearest, around):
    """The rule that was decided in advance."""
    return min(nearest, around) - MARGIN <= paris <= max(nearest, around) + MARGIN


def smallest_effect(db, stations, weeks, demand=1.0, trials=1000):
    """How many more customers must a sign get to go on, before a street trial can see it? As a share of all who meet
    an empty station.

    The trial: stations in pairs, one of each pair gets a sign to the nearest bike, and after half the time the signs
    change place. Extra bikes are counted at the station that the sign points to. It is played many times with the
    collected days. There were no signs, so every difference it finds is chance."""
    found = db.execute(f"SELECT a, day, SUM(nearest) AS went_on, SUM(customers) AS customers FROM moments "
                       f"WHERE {EMPTY} AND metres <= {SIGN} GROUP BY a, day").fetchnumpy()
    names, station = np.unique(found["a"], return_inverse=True)
    days, day = np.unique(found["day"], return_inverse=True)
    went_on, customers = np.zeros((2, len(names), len(days)))
    went_on[station, day], customers[station, day] = found["went_on"], found["customers"]
    pairs = np.argsort(-customers.sum(axis=1))[:stations].reshape(-1, 2)        # the stations with most customers
    rng = np.random.default_rng(1)
    differences = []
    for _ in range(trials):
        sign_first, sign_later = rng.permuted(pairs, axis=1).T
        half_1, half_2 = rng.integers(0, len(days), (2, weeks * 7 // 2))
        with_sign, without = (sum(went_on[np.ix_(*place)].sum() for place in places) / sum(customers[np.ix_(*place)].sum() for place in places)
                              for places in ([(sign_first, half_1), (sign_later, half_2)], [(sign_later, half_1), (sign_first, half_2)]))
        differences.append(with_sign - without)
    return CLEAR * np.std(differences) / demand


def customers_needed(goes_on, effect):
    """The same question in an app, where every customer is seen: how many are needed in each half?"""
    middle = goes_on + effect / 2
    return 2 * CLEAR ** 2 * middle * (1 - middle) / effect ** 2


def percent(share):
    return f"{round(share, 2) + 0:.0%}"             # + 0 turns -0% into 0%


def check(database):
    db = duckdb.connect(database, read_only=True)
    db.execute("SET memory_limit = '4GB'")
    prepare(db)
    demand = demand_now(db)
    used, met_an_empty_station = db.execute(f"""
        SELECT (SELECT SUM(customers) FROM moments WHERE {EMPTY}), SUM(trips_out / 12)
        FROM station_state JOIN demand_hour USING (station_id, day_type, hour) WHERE state = 'EMPTY'""").fetchone()
    print(f"Customers now, compared with last year: {percent(demand)}")
    print(f"Measured on {used:,.0f} customers, {percent(used / met_an_empty_station)} of those who met an empty station")

    print(f"\n{'Extra bikes, in % of customers':34}{'half hour before':>18}{'half hour after':>18}{'all the time':>15}")
    for name, what in (("nearest station with a bike", "nearest"), ("all stations within 515 metres", "around"),
                       ("as many, too far away", "far_away"), ("went on: around minus far away", WENT_ON)):
        before, after, always = (percent(share(db, what, when, demand)) for when in (BEFORE, AFTER, EMPTY))
        print(f"{name:34}{before:>18}{after:>18}{always:>15}")
    print(f"{'95% interval':34}" + "".join(f"{' to '.join(map(percent, interval(db, when=when, demand=demand))):>{width}}"
                                          for when, width in ((BEFORE, 18), (AFTER, 18), (EMPTY, 15))))
    busy = {"when": "TRUE", "demand": demand, "table": "as_busy"}
    print(f"{f'just as busy, {BIKES_LEFT} bikes or more left':34}{'':18}{percent(share(db, **busy)):>18}"
          f"   ({' to '.join(map(percent, interval(db, **busy)))})")

    print("\nWhich stations lend out more while A is empty? Extra bikes per station in 100 periods of five minutes")
    for low, high in ((0, 150), (150, 250), (250, 350), (350, 450), (450, 515), (515, 700), FAR):
        extra = db.execute(f"""
            SELECT 100 * AVG(o.extra - m.far_away / m.stations)
            FROM others o JOIN moments m USING (a, ts_utc)
            WHERE m.{EMPTY} AND other_empties = 0 AND o.metres > {low} AND o.metres <= {high}""").fetchone()[0]
        print(f"{f'{low} to {high} metres away':34}{extra:>18.1f}")

    print(f"\n{'Distance to the nearest bike':34}{'went on, nearest':>18}{'went on, around':>18}{'Paris rate':>15}")
    for low, high in ((0, 200), (200, 300), (300, WALK), (0, WALK)):
        when = f"{EMPTY} AND metres > {low} AND metres <= {high}"
        print(f"{f'{low} to {high} metres' if low or high < WALK else 'all':34}{percent(share(db, 'nearest', when, demand)):>18}"
              f"{percent(share(db, WENT_ON, when, demand)):>18}{percent(paris_rate(db, when)):>15}")

    goes_on = share(db, demand=demand)
    effect = (1 - goes_on) / 10
    print(f"\nIf a sign gets 1 in 10 of those who give up to go on, that is {percent(effect)} of all who meet an empty station."
          "\nA street trial can only see an effect if it is larger than this:")
    for stations, weeks in ((20, 4), (80, 8), (240, 12)):
        print(f"{f'{stations} stations, {weeks} weeks':34}{percent(smallest_effect(db, stations, weeks, demand)):>18}")
    print(f"In an app that sees every customer, {round(customers_needed(goes_on, effect), -2):,.0f} customers in each half are enough.")

    stays = paris_rate_stays(paris_rate(db), share(db, "nearest", demand=demand), share(db, demand=demand))
    print("\nThe Paris rate stays." if stays else "\nThe estimate of lost trips has to use our own answer.")
    db.close()


if __name__ == "__main__":
    check(config.find_database(sys.argv[1:2] or [config.DATABASE]))
