-- Clean -> summary. Every table here is rebuilt from scratch on each run.

-- 1. SNAPSHOTS: how many minutes does each snapshot stand for?
--    LEAD looks at the next snapshot. Long gaps are capped, not guessed.
CREATE OR REPLACE TABLE snapshots AS
WITH times AS (
    SELECT DISTINCT
        ts_utc,
        ts_utc AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/London' AS ts_london
    FROM station_status
),
in_period AS (
    SELECT * FROM times
    WHERE ts_london::DATE BETWEEN getvariable('from_date')::DATE AND getvariable('to_date')::DATE
)
SELECT
    ts_utc,
    ts_london,
    CASE WHEN isodow(ts_london) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type,
    hour(ts_london) AS hour,
    LEAST(
        COALESCE(date_diff('second', ts_utc, LEAD(ts_utc) OVER (ORDER BY ts_utc)) / 60.0, 5),
        getvariable('max_minutes')
    ) AS minutes
FROM in_period;

-- 2. OPEN STATIONS: only stations that were still there in the last snapshot of the period.
--    No point in sending a van to a station that has been removed.
CREATE OR REPLACE TABLE open_stations AS
SELECT s.*
FROM stations s
WHERE s.station_id IN (
    SELECT station_id FROM station_status WHERE ts_utc = (SELECT MAX(ts_utc) FROM snapshots)
);

-- 3. STATE of every station in every snapshot, seen from the customer's side.
CREATE OR REPLACE VIEW station_state AS
SELECT
    st.station_id, st.ts_utc, st.docks, st.bikes, st.empty_docks,
    sn.ts_london, sn.day_type, sn.hour, sn.minutes,
    CASE
        WHEN st.bikes = 0 AND st.empty_docks = 0 THEN 'OUT_OF_SERVICE'
        WHEN st.bikes = 0                        THEN 'EMPTY'
        WHEN st.empty_docks = 0                  THEN 'FULL'
        ELSE 'OK'
    END AS state
FROM station_status st
JOIN snapshots sn USING (ts_utc)
JOIN open_stations USING (station_id);

-- 4. NEIGHBOURS: other stations close enough to walk to (haversine formula).
CREATE OR REPLACE TABLE neighbours AS
WITH pairs AS (
    SELECT
        a.station_id, b.station_id AS neighbour_id,
        2 * 6371000 * ASIN(SQRT(
            POWER(SIN(RADIANS(b.lat - a.lat) / 2), 2)
            + COS(RADIANS(a.lat)) * COS(RADIANS(b.lat)) * POWER(SIN(RADIANS(b.lon - a.lon) / 2), 2)
        )) AS metres
    FROM stations a
    JOIN stations b ON a.station_id <> b.station_id
)
SELECT * FROM pairs WHERE metres * getvariable('give_up_per_metre') < 1;

-- 5. NEAREST BIKE: every time a station is empty, how far is it to a station that has one?
--    Every metre makes a few customers give up. If no bike is near, everyone does.
CREATE OR REPLACE TABLE empty_moments AS
WITH nearest AS (
    SELECT e.station_id, e.ts_utc, MIN(n.metres) FILTER (st.bikes > 0) AS metres
    FROM station_state e
    LEFT JOIN neighbours n USING (station_id)
    LEFT JOIN station_status st ON st.station_id = n.neighbour_id AND st.ts_utc = e.ts_utc
    WHERE e.state = 'EMPTY'
    GROUP BY e.station_id, e.ts_utc
)
SELECT
    station_id, ts_utc,
    COALESCE(metres * getvariable('give_up_per_metre'), 1) AS give_up,
    CASE WHEN metres <= getvariable('walk_metres') THEN 0
         ELSE COALESCE(metres * getvariable('give_up_per_metre'), 1) END AS give_up_low
FROM nearest;

-- 6. AVAILABILITY per station, day and hour, in minutes.
--    A station that is closed for a while is not in the feed. That time counts as time without loss, so shares are
--    always of the minutes that were collected. Otherwise a station that was open for two days can top the list.
CREATE OR REPLACE TABLE collected AS
SELECT ts_london::DATE AS day, day_type, hour, SUM(minutes) AS minutes FROM snapshots GROUP BY ALL;

CREATE OR REPLACE TABLE availability_day AS
SELECT
    s.station_id, s.ts_london::DATE AS day, s.day_type, s.hour,
    SUM(CASE WHEN s.state = 'FULL'  THEN s.minutes ELSE 0 END) AS full_min,
    SUM(CASE WHEN s.state = 'EMPTY' THEN s.minutes ELSE 0 END) AS empty_min,
    SUM(COALESCE(s.minutes * m.give_up, 0))                    AS give_up_min,      -- empty minutes x share who give up
    SUM(COALESCE(s.minutes * m.give_up_low, 0))                AS give_up_min_low,
    MIN(s.bikes)                                               AS lowest_bikes
FROM station_state s
LEFT JOIN empty_moments m ON m.station_id = s.station_id AND m.ts_utc = s.ts_utc
WHERE s.state <> 'OUT_OF_SERVICE'
GROUP BY s.station_id, s.ts_london::DATE, s.day_type, s.hour;

CREATE OR REPLACE TABLE days AS
SELECT DISTINCT day, day_type FROM collected;

-- 7. NORMAL DEMAND per station, day type and hour, from the journey files.
CREATE OR REPLACE TABLE demand_hour AS
WITH moves AS (     -- every trip is one bike out at the start and one bike in at the end
    SELECT start_station_id AS station_id, start_time AS moment, 1 AS bike_out, 0 AS bike_in FROM trips
    UNION ALL
    SELECT end_station_id, end_time, 0, 1 FROM trips
),
with_day_type AS (
    SELECT *, CASE WHEN isodow(moment) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type
    FROM moves
    WHERE station_id IS NOT NULL AND moment::DATE <= (SELECT MAX(start_time)::DATE FROM trips)
),
open_days AS (      -- days with at least one trip: a few stations were closed for part of the period
    SELECT station_id, day_type, COUNT(DISTINCT moment::DATE) AS n_days
    FROM with_day_type GROUP BY ALL
)
SELECT
    m.station_id, m.day_type, hour(m.moment) AS hour,
    SUM(m.bike_out) / ANY_VALUE(o.n_days) AS trips_out,    -- average per day in this hour
    SUM(m.bike_in)  / ANY_VALUE(o.n_days) AS trips_in
FROM with_day_type m
JOIN open_days o USING (station_id, day_type)
GROUP BY ALL;

-- 8. THE CORE METRIC: lost trips = share of the hour without a bike x normal trips that hour x share who give up.
--    Nobody knows what a customer does at an empty station, so there are three answers:
--    high    everyone gives up
--    likely  the further away the next bike is, the more of them give up
--    low     the same, but everyone walks if the next bike is within 300 metres
CREATE OR REPLACE TABLE lost_hour AS
WITH availability AS (
    SELECT station_id, day_type, hour,
        SUM(empty_min) AS empty_min, SUM(full_min) AS full_min,
        SUM(give_up_min) AS give_up_min, SUM(give_up_min_low) AS give_up_min_low
    FROM availability_day
    GROUP BY station_id, day_type, hour
),
collected_hour AS (
    SELECT day_type, hour, SUM(minutes) AS minutes FROM collected GROUP BY ALL
)
SELECT
    a.station_id, a.day_type, a.hour,
    CASE a.day_type WHEN 'weekday' THEN 5 ELSE 2 END            AS days_per_week,
    a.empty_min / c.minutes                                     AS empty_share,
    a.full_min / c.minutes                                      AS full_share,
    COALESCE(d.trips_out, 0)                                    AS trips_out,
    COALESCE(d.trips_in, 0)                                     AS trips_in,
    a.empty_min       / c.minutes * COALESCE(d.trips_out, 0)    AS lost_trips_high,
    a.give_up_min     / c.minutes * COALESCE(d.trips_out, 0)    AS lost_trips,
    a.give_up_min_low / c.minutes * COALESCE(d.trips_out, 0)    AS lost_trips_low,
    a.full_min        / c.minutes * COALESCE(d.trips_in, 0)     AS blocked_returns
FROM availability a
JOIN collected_hour c USING (day_type, hour)
LEFT JOIN demand_hour d USING (station_id, day_type, hour);

-- 9. The same per single day, for the refill plan. An average hides that Monday was empty and Tuesday was not.
CREATE OR REPLACE TABLE lost_day AS
SELECT
    a.station_id, a.day, a.day_type, a.hour,
    a.empty_min   / c.minutes * d.trips_out AS turned_away,     -- customers who met an empty station
    a.give_up_min / c.minutes * d.trips_out AS lost_trips       -- those of them who gave up
FROM availability_day a
JOIN collected c USING (day, day_type, hour)
JOIN demand_hour d USING (station_id, day_type, hour)
WHERE a.empty_min > 0 AND d.trips_out > 0;

-- 10. SPARE BIKES: bikes that stood unused for the rest of the day, on at least four days out of five.
--     A van can take those without causing a new empty station. A closed station has none.
CREATE OR REPLACE TABLE unused_bikes AS
WITH open_hours AS (
    SELECT station_id, day, hour,
           MIN(lowest_bikes) OVER (PARTITION BY station_id, day ORDER BY hour
                                   ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) AS bikes
    FROM availability_day
)
SELECT s.station_id, c.day, c.day_type, c.hour, COALESCE(o.bikes, 0) AS bikes
FROM (SELECT DISTINCT station_id FROM availability_day) s
CROSS JOIN collected c
LEFT JOIN open_hours o ON o.station_id = s.station_id AND o.day = c.day AND o.hour = c.hour;

CREATE OR REPLACE TABLE spare_bikes AS
SELECT station_id, day_type, hour, quantile_disc(bikes, 0.2) AS bikes
FROM unused_bikes
GROUP BY station_id, day_type, hour;

-- 11. ONE ROW PER STATION, with ranking and running total.
CREATE OR REPLACE TABLE station_summary AS
WITH per_station AS (
    SELECT
        station_id,
        SUM(trips_out * days_per_week)       AS trips_week,
        SUM(lost_trips * days_per_week)      AS lost_trips_week,
        SUM(lost_trips_low * days_per_week)  AS lost_trips_week_low,
        SUM(lost_trips_high * days_per_week) AS lost_trips_week_high,
        SUM(lost_trips * days_per_week) * getvariable('income_per_trip') AS lost_gbp_week,
        SUM(blocked_returns * days_per_week) AS blocked_returns_week,
        SUM(empty_share * days_per_week) / 7 AS empty_hours_day,
        SUM(full_share * days_per_week) / 7  AS full_hours_day
    FROM lost_hour
    GROUP BY station_id
),
worst AS (
    SELECT station_id, day_type AS worst_day_type, hour AS worst_hour
    FROM lost_hour
    WHERE lost_trips > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY lost_trips DESC, hour) = 1
)
SELECT
    s.station_id, s.name, s.borough, s.zone, s.lat, s.lon, s.docks,
    p.* EXCLUDE (station_id),
    w.worst_day_type, w.worst_hour,
    RANK() OVER (ORDER BY p.lost_trips_week DESC) AS loss_rank,
    RANK() OVER (PARTITION BY s.borough ORDER BY p.lost_trips_week DESC) AS loss_rank_borough,
    SUM(p.lost_trips_week) OVER (ORDER BY p.lost_trips_week DESC, s.station_id)
        / NULLIF(SUM(p.lost_trips_week) OVER (), 0) AS running_share
FROM per_station p
JOIN open_stations s USING (station_id)
LEFT JOIN worst w USING (station_id);

-- 12. BOROUGH AND ZONE SUMMARIES for the borough leads.
CREATE OR REPLACE TABLE borough_summary AS
SELECT
    borough,
    COUNT(*)                          AS stations,
    SUM(trips_week)                   AS trips_week,
    SUM(lost_trips_week)              AS lost_trips_week,
    SUM(lost_gbp_week)                AS lost_gbp_week,
    AVG(lost_trips_week)              AS avg_lost_per_station,
    MEDIAN(lost_trips_week)           AS median_lost_per_station,
    arg_max(name, lost_trips_week)    AS worst_station,
    COALESCE(SUM(lost_trips_week) / NULLIF(SUM(trips_week), 0), 0) AS loss_rate
FROM station_summary
GROUP BY borough;

CREATE OR REPLACE TABLE zone_hour AS
SELECT
    s.zone, l.day_type, l.hour,
    AVG(l.empty_share)  AS empty_share,
    AVG(l.full_share)   AS full_share,
    SUM(l.lost_trips)   AS lost_trips
FROM lost_hour l JOIN station_summary s USING (station_id)
GROUP BY s.zone, l.day_type, l.hour;

-- 13. REFILL LIST: the worst three hours in a row for every station, and how many bikes it needs by then.
--     Only stations that need at least three bikes, and that ran out on at least three days. One bad day is not a habit.
CREATE OR REPLACE TABLE refill_list AS
WITH windows AS (   -- trips lost in three hours in a row, for every possible start hour
    SELECT
        station_id, day_type, hour AS from_hour,
        SUM(lost_trips)  OVER w AS lost_trips,
        AVG(empty_share) OVER w AS empty_share
    FROM lost_hour
    WINDOW w AS (PARTITION BY station_id, day_type ORDER BY hour ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING)
),
worst AS (
    SELECT * FROM windows
    WHERE lost_trips > 0 AND from_hour BETWEEN 5 AND 21
    QUALIFY ROW_NUMBER() OVER (PARTITION BY station_id, day_type ORDER BY lost_trips DESC, from_hour) = 1
),
per_day AS (        -- customers turned away in that window on every single day, also the days with none
    SELECT w.station_id, w.day_type, d.day, COALESCE(SUM(l.turned_away), 0) AS turned_away
    FROM worst w
    JOIN days d USING (day_type)
    LEFT JOIN lost_day l ON l.station_id = w.station_id AND l.day = d.day
                        AND l.hour BETWEEN w.from_hour AND w.from_hour + 2
    GROUP BY w.station_id, w.day_type, d.day
),
bikes AS (          -- enough on four days out of five
    SELECT station_id, day_type, CEIL(quantile_disc(turned_away, 0.8)) AS bikes
    FROM per_day GROUP BY ALL
    HAVING bikes >= 3 AND COUNT(*) FILTER (turned_away > 0) >= 3
)
SELECT
    RANK() OVER (PARTITION BY w.day_type ORDER BY w.lost_trips DESC) AS priority,
    w.day_type, w.station_id, s.name, s.borough, s.zone,
    w.from_hour, w.from_hour + 3 AS to_hour, w.empty_share, w.lost_trips,
    LEAST(b.bikes, s.docks, getvariable('van_capacity'))::INTEGER AS bikes_to_bring     -- never more than a van can carry
FROM worst w
JOIN bikes b USING (station_id, day_type)
JOIN station_summary s USING (station_id);

-- 14. DAILY TRIPS per station for the station managers.
CREATE OR REPLACE TABLE trips_day AS
SELECT start_station_id AS station_id, start_time::DATE AS day,
       COUNT(*) AS trips,
       COUNT(*) FILTER (bike_type = 'ebike') AS ebike_trips
FROM trips WHERE start_station_id IS NOT NULL
GROUP BY ALL;

-- 15. BIKES MOVED BY VAN: a bike that ends one trip at A and starts its next trip at B was carried there.
--     This shows the refilling that is already going on. Average per weekday. Left out: moves under
--     100 metres (two stations side by side) and pauses of more than three days (probably a repair).
CREATE OR REPLACE TABLE moved_bikes AS
WITH chain AS (
    SELECT end_station_id AS from_station, end_time,
           LEAD(start_station_id) OVER next_trip AS to_station,
           LEAD(start_time)       OVER next_trip AS next_start
    FROM trips
    WINDOW next_trip AS (PARTITION BY bike ORDER BY start_time, trip_id)
),
moves AS (
    SELECT c.from_station, c.to_station
    FROM chain c
    LEFT JOIN neighbours n ON n.station_id = c.from_station AND n.neighbour_id = c.to_station AND n.metres < 100
    WHERE c.from_station <> c.to_station AND n.metres IS NULL
      AND isodow(c.end_time) <= 5 AND c.next_start < c.end_time + INTERVAL 3 DAY
),
weekdays AS (
    SELECT COUNT(DISTINCT start_time::DATE) AS n FROM trips WHERE isodow(start_time) <= 5
)
SELECT
    s.station_id,
    (SELECT COUNT(*) FROM moves WHERE from_station = s.station_id) / w.n AS taken_away,
    (SELECT COUNT(*) FROM moves WHERE to_station = s.station_id) / w.n   AS brought_in
FROM station_summary s, weekdays w;
