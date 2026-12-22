"""Do customers go on to another station when theirs is empty? Measured in the collected data.

    python src/check_giving_up.py

The estimate of lost trips rests on a study from Paris. This asks our own data the same question. If customers go on,
the nearest station that has a bike must lend out more bikes while a station is empty. For every moment a station A is empty:

    extra bikes = bikes that leave the nearest station B in the next five minutes
                  - what normally leaves B in the same hour and day type, when A has bikes
    share who went on = extra bikes / customers who normally come to A in five minutes

Two controls show if the answer can be trusted:
  * the same measurement with a station 700 to 1,200 metres away, too far to walk to, should give about 0%
  * a known share is planted in the data, and the method should find it

Decided before the answer was known: if our own share is within 15 percentage points of what the Paris rate gives,
the Paris rate stays. Otherwise the estimate of lost trips has to use our own numbers.

It needs the full database, with every snapshot.
"""
import sys

import duckdb

import config

BANDS = [(0, 200), (200, 300), (300, 515)]      # metres to the nearest station that has a bike
MIN_CUSTOMERS = 2           # only hours when at least two customers normally come to A
SEEN = 0.81                 # share of all journeys that can be seen as bikes leaving between two snapshots.
                            # Measured on the demo data, which replays real journeys


def prepare(db, planted=0.0):
    """Bikes out of every station between two snapshots, and where a customer would go in every empty moment."""
    db.execute("""
        CREATE OR REPLACE TEMP TABLE steps AS
        SELECT station_id, ts_utc, day_type, hour, week(ts_london) AS week, state, bikes,
               bikes - LEAD(bikes) OVER w AS bikes_out,        -- out minus in
               date_diff('minute', ts_utc, LEAD(ts_utc) OVER w) AS minutes_to_next
        FROM station_state
        WINDOW w AS (PARTITION BY station_id ORDER BY ts_utc)""")
    db.execute("""DELETE FROM steps WHERE minutes_to_next IS NULL OR minutes_to_next > 7 OR state = 'OUT_OF_SERVICE'
                  OR abs(bikes_out) > 4""")                     # more than four at once is a van
    db.execute("""
        CREATE OR REPLACE TEMP TABLE pairs AS
        SELECT a.station_id AS a, b.station_id AS b,
               111195 * sqrt(power(a.lat - b.lat, 2) + power((a.lon - b.lon) * cos(radians(a.lat)), 2)) AS metres
        FROM open_stations a JOIN open_stations b ON a.station_id <> b.station_id""")
    for table, distance, order in (("next_station", "metres <= 515", "p.metres"),
                                   ("far_station", "metres BETWEEN 700 AND 1200", "hash(p.b)")):
        db.execute(f"""
            CREATE OR REPLACE TEMP TABLE {table} AS
            SELECT p.a, p.b, p.metres, x.ts_utc, x.day_type, x.hour, x.week, d.trips_out / 12 AS customers
            FROM (SELECT * FROM pairs WHERE {distance}) p
            JOIN steps x ON x.station_id = p.a AND x.state = 'EMPTY'
            JOIN steps y ON y.station_id = p.b AND y.ts_utc = x.ts_utc AND y.bikes > 0
            JOIN demand_hour d ON d.station_id = p.a AND d.day_type = x.day_type AND d.hour = x.hour
            WHERE d.trips_out >= {MIN_CUSTOMERS}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY p.a, x.ts_utc ORDER BY {order}) = 1""")
    if planted:
        db.execute("SELECT setseed(0.5)")
        db.execute("""
            CREATE OR REPLACE TEMP TABLE planted AS
            SELECT b, ts_utc, SUM(floor(? * customers) + (random() < ? * customers - floor(? * customers))::INT) AS bikes
            FROM next_station GROUP BY ALL""", [planted] * 3)
        db.execute("""UPDATE steps SET bikes_out = bikes_out + planted.bikes FROM planted
                      WHERE steps.station_id = planted.b AND steps.ts_utc = planted.ts_utc""")


def share_who_went_on(db, table="next_station", moments="TRUE", demand=1.0):
    """Extra bikes out of B divided by the customers of A. demand: customers now, compared with last year."""
    extra, customers = db.execute(f"""
        WITH normal AS (
            SELECT p.a, p.b, y.day_type, y.hour, AVG(y.bikes_out) AS bikes_out
            FROM (SELECT DISTINCT a, b FROM {table}) p
            JOIN steps y ON y.station_id = p.b AND y.bikes > 0
            JOIN steps x ON x.station_id = p.a AND x.ts_utc = y.ts_utc AND x.state <> 'EMPTY'
            GROUP BY ALL
        )
        SELECT SUM(y.bikes_out - n.bikes_out), SUM(e.customers)
        FROM {table} e
        JOIN steps y ON y.station_id = e.b AND y.ts_utc = e.ts_utc
        JOIN normal n ON n.a = e.a AND n.b = e.b AND n.day_type = e.day_type AND n.hour = e.hour
        WHERE {moments}""").fetchone()
    return extra / (customers * demand)


def demand_now(db):
    """Bikes seen leaving, compared with last year's journeys. 1.0 means as many customers as last year."""
    seen, journeys = db.execute("""
        SELECT SUM(bikes_out) FILTER (bikes_out > 0), SUM(trips_out / 12)
        FROM steps JOIN demand_hour USING (station_id, day_type, hour)""").fetchone()
    return seen / journeys / SEEN


def check(database):
    db = duckdb.connect(database, read_only=True)
    db.execute("SET memory_limit = '4GB'")
    prepare(db)
    demand = demand_now(db)
    print(f"Customers now, compared with last year: {demand:.0%}\n")

    print(f"{'Nearest station with a bike':30}{'went on, measured':>18}{'assumed (Paris rate)':>22}")
    for low, high in BANDS + [(0, 515)]:
        moments = f"metres > {low} AND metres <= {high}"
        assumed = db.execute(f"""SELECT 1 - SUM(metres * customers) / SUM(customers) * {config.GIVE_UP_PER_METRE}
                                 FROM next_station WHERE {moments}""").fetchone()[0]
        name = "all of them" if (low, high) == (0, 515) else f"{low} to {high} metres away"
        print(f"{name:30}{share_who_went_on(db, moments=moments, demand=demand):>18.0%}{assumed:>22.0%}")
    weeks = [row[0] for row in db.execute("SELECT DISTINCT week FROM next_station ORDER BY 1").fetchall()]
    by_week = [f"{share_who_went_on(db, moments=f'e.week = {week}', demand=demand):.0%}" for week in weeks]
    print(f"{'week by week':30}{', '.join(by_week):>18}")

    print(f"\nControl 1. A station 700 to 1,200 metres away instead: {share_who_went_on(db, 'far_station', demand=demand):.0%} (should be 0%)")
    before = share_who_went_on(db, demand=demand)
    for planted in (0.3, 0.6):
        prepare(db, planted)
        print(f"Control 2. {planted:.0%} more customers planted: found {share_who_went_on(db) - before * demand:.0%}")
    db.close()


if __name__ == "__main__":
    check(sys.argv[1] if len(sys.argv) > 1 else config.DATABASE)
