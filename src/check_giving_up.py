"""Do customers go on to another station when theirs is empty? Measured in the collected data.

    python src/check_giving_up.py

The estimate of lost trips rests on a study from Paris. This asks our own data the same question. If customers go on,
the stations nearby must lend out more bikes while a station is empty. For every empty station A and a station B nearby:

    share who went on = extra bikes that leave B while A is empty (compared with the same hour when A has bikes)
                        / customers who normally come to A in that time

Two controls show if the answer can be trusted:
  * stations 700 to 1,200 metres away are too far to walk to, so they should hardly change
  * a known share is planted in the data, to see if the method finds it

It needs the full database, with every snapshot.
"""
import sys

import duckdb

import config

BANDS = [(0, 200), (200, 300), (300, 400), (400, 515)]      # metres to the nearest other station


def prepare(db, planted=0.0):
    """Bikes that leave every station between two snapshots, and which stations are close to each other."""
    db.execute("""
        CREATE OR REPLACE TEMP TABLE steps AS
        SELECT station_id, ts_utc, day_type, hour, state, bikes,
               bikes - LEAD(bikes) OVER w AS gone,
               date_diff('minute', ts_utc, LEAD(ts_utc) OVER w) AS minutes_to_next
        FROM station_state
        WINDOW w AS (PARTITION BY station_id ORDER BY ts_utc)""")
    db.execute("DELETE FROM steps WHERE minutes_to_next IS NULL OR minutes_to_next > 7 OR state = 'OUT_OF_SERVICE'")
    db.execute("""
        CREATE OR REPLACE TEMP TABLE close_by AS
        SELECT station_id AS a, neighbour_id AS b, metres,
               ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY metres) AS nearest
        FROM neighbours JOIN open_stations USING (station_id)
        WHERE neighbour_id IN (SELECT station_id FROM open_stations)""")
    db.execute("""
        CREATE OR REPLACE TEMP TABLE far_away AS
        SELECT a.station_id AS a, b.station_id AS b
        FROM open_stations a JOIN open_stations b
          ON 111195 * sqrt(power(a.lat - b.lat, 2) + power((a.lon - b.lon) * cos(radians(a.lat)), 2)) BETWEEN 700 AND 1200
        QUALIFY ROW_NUMBER() OVER (PARTITION BY a.station_id ORDER BY hash(b.station_id)) <= 6""")
    if planted:
        db.execute("SELECT setseed(0.5)")
        db.execute("""
            CREATE OR REPLACE TEMP TABLE planted AS
            SELECT c.b AS station_id, x.ts_utc, COUNT(*) AS customers
            FROM close_by c JOIN steps x ON x.station_id = c.a
            JOIN demand_hour d ON d.station_id = c.a AND d.day_type = x.day_type AND d.hour = x.hour
            WHERE c.nearest = 1 AND x.state = 'EMPTY' AND random() < ? * d.trips_out / 12 GROUP BY ALL""", [planted])
        db.execute("""UPDATE steps SET gone = gone + customers FROM planted
                      WHERE steps.station_id = planted.station_id AND steps.ts_utc = planted.ts_utc""")
    db.execute("UPDATE steps SET gone = 0 WHERE gone < 0 OR gone > 4")          # more than four at once is a van


def compare(db, pairs):
    """Bikes leaving B while A is empty against the same hour and day type when A has bikes.
    Returns (extra bikes, bikes in a normal hour, customers who normally come to A, number of stations A)."""
    return db.execute(f"""
        WITH cells AS (
            SELECT p.a, p.b, x.day_type, x.hour,
                   COUNT(*) FILTER (x.state = 'EMPTY')      AS moments,
                   AVG(y.gone) FILTER (x.state = 'EMPTY')   AS while_empty,
                   AVG(y.gone) FILTER (x.state <> 'EMPTY')  AS normal
            FROM ({pairs}) p
            JOIN steps x ON x.station_id = p.a
            JOIN steps y ON y.station_id = p.b AND y.ts_utc = x.ts_utc AND y.bikes > 0
            GROUP BY ALL
            HAVING while_empty IS NOT NULL AND normal IS NOT NULL
        ),
        customers AS (      -- counted once per station A, also when several stations B are close
            SELECT c.a, c.day_type, c.hour, MAX(c.moments) * ANY_VALUE(d.trips_out) / 12 AS n
            FROM cells c JOIN demand_hour d ON d.station_id = c.a AND d.day_type = c.day_type AND d.hour = c.hour GROUP BY ALL
        )
        SELECT SUM(moments * (while_empty - normal)), SUM(moments * normal), (SELECT SUM(n) FROM customers), COUNT(DISTINCT a)
        FROM cells""").fetchone()


def share_who_went_on(db, pairs, general_change):
    extra, normal, customers, stations = compare(db, pairs)
    return (extra - general_change * normal) / customers, stations


def check(database):
    db = duckdb.connect(database, read_only=True)
    db.execute("SET memory_limit = '2GB'")
    rate = config.GIVE_UP_PER_METRE
    prepare(db)
    extra, normal, _, _ = compare(db, "SELECT * FROM far_away")
    general = extra / normal
    print(f"Control 1. Bikes leaving stations 700 to 1,200 metres away while a station is empty: {general:+.1%}")
    print(f"\n{'Nearest other station':24}{'stations':>10}{'went there':>12}{'Paris study':>13}")
    for low, high in BANDS:
        pairs = f"SELECT a, b FROM close_by WHERE nearest = 1 AND metres > {low} AND metres <= {high}"
        share, stations = share_who_went_on(db, pairs, general)
        paris = db.execute(f"SELECT 1 - AVG(metres) * {rate} FROM close_by WHERE nearest = 1 AND metres > {low} AND metres <= {high}").fetchone()[0]
        print(f"{f'{low} to {high} metres':24}{stations:>10}{share:>12.0%}{paris:>13.0%}")
    share, stations = share_who_went_on(db, "SELECT a, b FROM close_by WHERE metres <= 515", general)
    print(f"{'any within 515 metres':24}{stations:>10}{share:>12.0%}")

    print("\nControl 2. A planted share of customers who go to the nearest station, and what the method finds:")
    prepare(db)
    before, _ = share_who_went_on(db, "SELECT a, b FROM close_by WHERE nearest = 1", general)
    for planted in (0.25, 0.5):
        prepare(db, planted)
        after, _ = share_who_went_on(db, "SELECT a, b FROM close_by WHERE nearest = 1", general)
        print(f"  planted {planted:.0%}, found {after - before:.0%}")
    db.close()


if __name__ == "__main__":
    check(sys.argv[1] if len(sys.argv) > 1 else config.DATABASE)
