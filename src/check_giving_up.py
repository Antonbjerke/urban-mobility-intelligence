"""Do customers go on to another station when theirs is empty? Measured in the collected data.

    python src/check_giving_up.py

The estimate of lost trips rests on a study from Paris. This asks our own data the same question. If customers go on,
the stations around must lend out more bikes while a station is empty. For every moment a station A is empty:

    extra bikes = bikes that leave another station B in the next five minutes
                  - what normally leaves B in the same hour and day type, when A has bikes
    share who went on = extra bikes / customers who normally come to A in five minutes

Nobody knows which station a customer goes on to, so it is measured in two ways:
  * nearest: B is the nearest station that has a bike. Too low if some customers choose another one
  * around:  B is every station within 515 metres that has a bike. On a busy day all of them lend out more anyway,
             so the same is measured for as many stations 700 to 1,200 metres away, too far to walk to, and subtracted

Decided before the answer was known: if the Paris rate is between the two answers, or within 15 percentage points of
one of them, it stays. Otherwise the estimate of lost trips has to use our own answer, the one closest to the Paris rate.

Three controls show if the answers can be trusted:
  * the extra bikes should start when A becomes empty, not before
  * a single station 700 to 1,200 metres away should give about 0%
  * a known share is planted in the data, and both ways should find it

It needs the full database, with every snapshot.
"""
import sys

import duckdb

import config

BANDS = [(0, 200), (200, 300), (300, 515)]      # metres to the nearest station that has a bike
MIN_CUSTOMERS = 2           # only hours when at least two customers normally come to A
MARGIN = 0.15               # how far the Paris rate may be from our own answers
SEEN = 0.81                 # share of all journeys that can be seen as bikes leaving between two snapshots.
                            # Measured on the demo data, which replays real journeys
EMPTY = "minutes > 0"                           # minutes since A became empty, negative: until it does
BEFORE = "minutes BETWEEN -30 AND -1"
AFTER = "minutes BETWEEN 1 AND 30"


def prepare(db, planted=0.0):
    """Bikes out of every station between two snapshots, and where a customer of A could go instead."""
    db.execute("""
        CREATE OR REPLACE TEMP TABLE steps AS
        SELECT station_id, ts_utc, day_type, hour, week(ts_london) AS week, state, bikes,
               bikes - LEAD(bikes) OVER w AS bikes_out,        -- out minus in
               date_diff('minute', ts_utc, LEAD(ts_utc) OVER w) AS minutes_to_next,
               CASE WHEN state = 'EMPTY'
                    THEN COALESCE(date_diff('minute', MAX(ts_utc) FILTER (state <> 'EMPTY') OVER so_far, ts_utc), 9999)
                    ELSE date_diff('minute', MIN(ts_utc) FILTER (state = 'EMPTY') OVER from_now, ts_utc) END AS minutes
        FROM station_state
        WINDOW w AS (PARTITION BY station_id ORDER BY ts_utc),
               so_far AS (PARTITION BY station_id ORDER BY ts_utc ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW),
               from_now AS (PARTITION BY station_id ORDER BY ts_utc ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING)""")
    db.execute("""DELETE FROM steps WHERE minutes_to_next IS NULL OR minutes_to_next > 7 OR state = 'OUT_OF_SERVICE'
                  OR abs(bikes_out) > 4""")                     # more than four at once is a van
    db.execute("""
        CREATE OR REPLACE TEMP TABLE pairs AS
        SELECT a.station_id AS a, b.station_id AS b,
               111195 * sqrt(power(a.lat - b.lat, 2) + power((a.lon - b.lon) * cos(radians(a.lat)), 2)) AS metres
        FROM open_stations a JOIN open_stations b ON a.station_id <> b.station_id""")
    # nr: 1 is the nearest station with a bike, 2 the second nearest. Far away the order does not matter.
    for table, distance, order in (("around", "metres <= 515", "p.metres"),
                                   ("far_away", "metres BETWEEN 700 AND 1200", "hash(p.b)")):
        db.execute(f"""
            CREATE OR REPLACE TEMP TABLE {table} AS
            SELECT p.a, p.b, p.metres, x.ts_utc, x.day_type, x.hour, x.week, x.minutes, d.trips_out / 12 AS customers,
                   ROW_NUMBER() OVER (PARTITION BY p.a, x.ts_utc ORDER BY {order}) AS nr
            FROM (SELECT * FROM pairs WHERE {distance}) p
            JOIN steps x ON x.station_id = p.a AND x.minutes >= -30
            JOIN steps y ON y.station_id = p.b AND y.ts_utc = x.ts_utc AND y.bikes > 0
            JOIN demand_hour d ON d.station_id = p.a AND d.day_type = x.day_type AND d.hour = x.hour
            WHERE d.trips_out >= {MIN_CUSTOMERS}""")
    # As many stations far away as around, in every moment.
    db.execute("""
        CREATE OR REPLACE TEMP TABLE far_away AS
        SELECT far_away.* FROM far_away
        JOIN (SELECT a, ts_utc, COUNT(*) AS n FROM around GROUP BY ALL) c ON c.a = far_away.a AND c.ts_utc = far_away.ts_utc
        WHERE nr <= n""")
    if planted:
        db.execute("SELECT setseed(0.5)")
        db.execute(f"""
            CREATE OR REPLACE TEMP TABLE planted AS
            SELECT b, ts_utc, SUM(floor(? * customers) + (random() < ? * customers - floor(? * customers))::INT) AS bikes
            FROM around WHERE nr = 1 AND {EMPTY} GROUP BY ALL""", [planted] * 3)
        db.execute("""UPDATE steps SET bikes_out = bikes_out + planted.bikes FROM planted
                      WHERE steps.station_id = planted.b AND steps.ts_utc = planted.ts_utc""")


def share_who_went_on(db, which="nr = 1", when=EMPTY, table="around", demand=1.0):
    """Extra bikes out of B divided by the customers of A. demand: customers now, compared with last year."""
    extra, customers = db.execute(f"""
        WITH moments AS (SELECT * FROM {table} WHERE {which} AND {when}),
        normal AS (
            SELECT p.a, p.b, y.day_type, y.hour, AVG(y.bikes_out) AS bikes_out
            FROM (SELECT DISTINCT a, b FROM moments) p
            JOIN steps y ON y.station_id = p.b AND y.bikes > 0
            JOIN steps x ON x.station_id = p.a AND x.ts_utc = y.ts_utc AND x.state <> 'EMPTY'
            GROUP BY ALL
        ),
        measured AS (       -- a station that is near several empty ones is only counted once
            SELECT m.a, m.ts_utc, m.customers, (y.bikes_out - n.bikes_out) / COUNT(*) OVER (PARTITION BY m.b, m.ts_utc) AS extra
            FROM moments m
            JOIN steps y ON y.station_id = m.b AND y.ts_utc = m.ts_utc
            JOIN normal n ON n.a = m.a AND n.b = m.b AND n.day_type = m.day_type AND n.hour = m.hour
        )
        SELECT SUM(extra), (SELECT SUM(customers) FROM (SELECT DISTINCT a, ts_utc, customers FROM measured))
        FROM measured""").fetchone()
    return extra / (customers * demand) if customers else 0.0


def went_on_around(db, when=EMPTY, demand=1.0):
    """All stations within 515 metres, minus as many stations far away."""
    return share_who_went_on(db, "TRUE", when, demand=demand) - share_who_went_on(db, "TRUE", when, "far_away", demand)


def demand_now(db):
    """Bikes seen leaving, compared with last year's journeys. 1.0 means as many customers as last year."""
    seen, journeys = db.execute("""
        SELECT SUM(bikes_out) FILTER (bikes_out > 0), SUM(trips_out / 12)
        FROM steps JOIN demand_hour USING (station_id, day_type, hour)""").fetchone()
    return seen / journeys / SEEN


def paris_rate(db, which="nr = 1"):
    """The share who go on that the estimate assumes, for the same customers."""
    return db.execute(f"""SELECT 1 - SUM(metres * customers) / SUM(customers) * {config.GIVE_UP_PER_METRE}
                          FROM around WHERE {which} AND {EMPTY}""").fetchone()[0]


def paris_rate_stays(paris, nearest, around):
    """The rule that was decided in advance."""
    return min(nearest, around) - MARGIN <= paris <= max(nearest, around) + MARGIN


def percent(share):
    return f"{round(share, 2) + 0:.0%}"         # + 0 turns -0% into 0%


def check(database):
    db = duckdb.connect(database, read_only=True)
    db.execute("SET memory_limit = '4GB'")
    prepare(db)
    demand = demand_now(db)
    print(f"Customers now, compared with last year: {percent(demand)}\n")

    print(f"{'Nearest station with a bike':32}{'went on, measured':>18}{'assumed (Paris rate)':>22}")
    for low, high in BANDS:
        which = f"nr = 1 AND metres > {low} AND metres <= {high}"
        measured = percent(share_who_went_on(db, which, demand=demand))
        print(f"{f'{low} to {high} metres away':32}{measured:>18}{percent(paris_rate(db, which)):>22}")
    nearest, around, paris = share_who_went_on(db, demand=demand), went_on_around(db, demand=demand), paris_rate(db)
    print(f"{'all of them':32}{percent(nearest):>18}{percent(paris):>22}")
    weeks = [row[0] for row in db.execute("SELECT DISTINCT week FROM around ORDER BY 1").fetchall()]
    by_week = [percent(share_who_went_on(db, f"nr = 1 AND week = {week}", demand=demand)) for week in weeks]
    print(f"{'week by week':32}{', '.join(by_week):>18}")
    print(f"{'All stations within 515 metres':32}{percent(around):>18}{percent(paris):>22}")
    print("\nThe Paris rate stays." if paris_rate_stays(paris, nearest, around)
          else "\nThe estimate of lost trips has to use our own answer.")

    print(f"\n{'Control 1. Does it start then?':32}{'half hour before':>18}{'half hour after':>18}")
    for name, which, table in (("nearest station with a bike", "nr = 1", "around"),
                               ("all stations within 515 metres", "TRUE", "around"), ("as many, too far away", "TRUE", "far_away")):
        before, after = (percent(share_who_went_on(db, which, when, table, demand)) for when in (BEFORE, AFTER))
        print(f"{name:32}{before:>18}{after:>18}")
    print(f"Control 2. A single station 700 to 1,200 metres away: "
          f"{percent(share_who_went_on(db, table='far_away', demand=demand))} (should be 0%)")
    for planted in (0.3, 0.6):
        prepare(db, planted)
        found, found_around = share_who_went_on(db) - nearest * demand, went_on_around(db) - around * demand
        print(f"Control 3. {planted:.0%} more customers planted: found {percent(found)} at the nearest station, "
              f"{percent(found_around)} around")
    db.close()


if __name__ == "__main__":
    check(config.find_database(sys.argv[1:2] or [config.DATABASE]))
