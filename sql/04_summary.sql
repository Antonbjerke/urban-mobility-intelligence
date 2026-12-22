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

-- 2. STATE of every station in every snapshot, seen from the customer's side.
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
JOIN snapshots sn USING (ts_utc);

-- 3. NEIGHBOURS: other stations within walking distance (haversine formula).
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
SELECT * FROM pairs WHERE metres <= 2000;

-- 4. Moments when a station was empty AND no station in walking distance had a bike.
CREATE OR REPLACE TABLE stranded AS
WITH empties AS (
    SELECT station_id, ts_utc FROM station_state WHERE state = 'EMPTY'
),
rescued AS (
    SELECT DISTINCT e.station_id, e.ts_utc
    FROM empties e
    JOIN neighbours n ON n.station_id = e.station_id AND n.metres <= getvariable('walk_metres')
    JOIN station_status st ON st.station_id = n.neighbour_id AND st.ts_utc = e.ts_utc
    WHERE st.bikes > 0
)
SELECT * FROM empties
EXCEPT
SELECT * FROM rescued;

-- 5. AVAILABILITY per station, day type and hour.
CREATE OR REPLACE TABLE availability_hour AS
SELECT
    s.station_id, s.day_type, s.hour,
    SUM(s.minutes)                                              AS observed_min,
    SUM(CASE WHEN s.state = 'EMPTY' THEN s.minutes ELSE 0 END)  AS empty_min,
    SUM(CASE WHEN s.state = 'FULL'  THEN s.minutes ELSE 0 END)  AS full_min,
    SUM(CASE WHEN x.station_id IS NOT NULL THEN s.minutes ELSE 0 END) AS stranded_min,
    AVG(s.bikes)                                                AS avg_bikes
FROM station_state s
LEFT JOIN stranded x ON x.station_id = s.station_id AND x.ts_utc = s.ts_utc
WHERE s.state <> 'OUT_OF_SERVICE'
GROUP BY s.station_id, s.day_type, s.hour;

-- 6. NORMAL DEMAND per station, day type and hour, from the journey files.
CREATE OR REPLACE TABLE demand_hour AS
WITH t AS (
    SELECT *,
        CASE WHEN isodow(start_time) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type
    FROM trips
),
days AS (
    SELECT day_type, COUNT(DISTINCT start_time::DATE) AS n_days FROM t GROUP BY day_type
),
starts AS (
    SELECT start_station_id AS station_id, day_type, hour(start_time) AS hour,
           COUNT(*) AS trips, SUM(price_gbp) AS revenue
    FROM t WHERE start_station_id IS NOT NULL GROUP BY ALL
),
ends AS (
    SELECT end_station_id AS station_id,
           CASE WHEN isodow(end_time) >= 6 THEN 'weekend' ELSE 'weekday' END AS day_type,
           hour(end_time) AS hour, COUNT(*) AS trips
    FROM t WHERE end_station_id IS NOT NULL AND end_time IS NOT NULL GROUP BY ALL
)
SELECT
    station_id, day_type, hour,
    COALESCE(s.trips, 0) / d.n_days   AS trips_out,    -- average per day in this hour
    COALESCE(e.trips, 0) / d.n_days   AS trips_in,
    COALESCE(s.revenue, 0) / d.n_days AS revenue
FROM starts s
FULL JOIN ends e USING (station_id, day_type, hour)
JOIN days d USING (day_type);

-- 7. THE CORE METRIC: lost trips = share of the hour the station was empty x normal trips that hour.
--    'max' assumes everyone who meets an empty station gives up.
--    'min' assumes everyone walks if another station within walking distance has a bike.
CREATE OR REPLACE TABLE lost_hour AS
SELECT
    a.station_id, a.day_type, a.hour,
    CASE a.day_type WHEN 'weekday' THEN 5 ELSE 2 END        AS days_per_week,
    a.empty_min / a.observed_min                            AS empty_share,
    a.full_min / a.observed_min                             AS full_share,
    COALESCE(d.trips_out, 0)                                AS trips_out,
    COALESCE(d.trips_in, 0)                                 AS trips_in,
    a.empty_min / a.observed_min * COALESCE(d.trips_out, 0) AS lost_trips_max,
    a.stranded_min / a.observed_min * COALESCE(d.trips_out, 0) AS lost_trips_min,
    a.empty_min / a.observed_min * COALESCE(d.revenue, 0)   AS lost_gbp_max,
    a.stranded_min / a.observed_min * COALESCE(d.revenue, 0) AS lost_gbp_min,
    a.full_min / a.observed_min * COALESCE(d.trips_in, 0)   AS blocked_returns
FROM availability_hour a
LEFT JOIN demand_hour d USING (station_id, day_type, hour)
WHERE a.observed_min > 0;

-- 8. ONE ROW PER STATION, with ranking and running total.
CREATE OR REPLACE TABLE station_summary AS
WITH per_station AS (
    SELECT
        l.station_id,
        SUM(l.trips_out * l.days_per_week)       AS trips_week,
        SUM(l.lost_trips_max * l.days_per_week)  AS lost_trips_week,
        SUM(l.lost_gbp_max * l.days_per_week)    AS lost_gbp_week,
        SUM(l.lost_gbp_min * l.days_per_week)    AS lost_gbp_week_min,
        SUM(l.blocked_returns * l.days_per_week) AS blocked_returns_week,
        SUM(l.empty_share * l.days_per_week) / 7 AS empty_hours_day,
        SUM(l.full_share * l.days_per_week) / 7  AS full_hours_day
    FROM lost_hour l
    GROUP BY l.station_id
),
revenue AS (
    SELECT station_id, SUM(revenue * CASE day_type WHEN 'weekday' THEN 5 ELSE 2 END) AS revenue_week
    FROM demand_hour GROUP BY station_id
),
worst AS (
    SELECT station_id, day_type AS worst_day_type, hour AS worst_hour
    FROM lost_hour
    WHERE lost_gbp_max > 0
    QUALIFY ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY lost_gbp_max DESC, hour) = 1
)
SELECT
    s.station_id, s.name, s.borough, s.zone, s.lat, s.lon, s.docks,
    p.* EXCLUDE (station_id),
    COALESCE(r.revenue_week, 0) AS revenue_week,
    w.worst_day_type, w.worst_hour,
    RANK() OVER (ORDER BY p.lost_gbp_week DESC) AS loss_rank,
    RANK() OVER (PARTITION BY s.borough ORDER BY p.lost_gbp_week DESC) AS loss_rank_borough,
    SUM(p.lost_gbp_week) OVER (ORDER BY p.lost_gbp_week DESC, s.station_id)
        / NULLIF(SUM(p.lost_gbp_week) OVER (), 0) AS running_share
FROM per_station p
JOIN stations s USING (station_id)
LEFT JOIN revenue r USING (station_id)
LEFT JOIN worst w USING (station_id);

-- 9. BOROUGH AND ZONE SUMMARIES for the borough leads.
CREATE OR REPLACE TABLE borough_summary AS
SELECT
    borough,
    COUNT(*)                         AS stations,
    SUM(trips_week)                  AS trips_week,
    SUM(revenue_week)                AS revenue_week,
    SUM(lost_gbp_week)               AS lost_gbp_week,
    SUM(lost_gbp_week_min)           AS lost_gbp_week_min,
    AVG(lost_gbp_week)               AS avg_lost_per_station,
    MEDIAN(lost_gbp_week)            AS median_lost_per_station,
    arg_max(name, lost_gbp_week)     AS worst_station,
    SUM(lost_gbp_week) / NULLIF(SUM(revenue_week), 0) AS loss_rate
FROM station_summary
GROUP BY borough;

CREATE OR REPLACE TABLE zone_hour AS
SELECT
    s.zone, l.day_type, l.hour,
    AVG(l.empty_share)    AS empty_share,
    AVG(l.full_share)     AS full_share,
    SUM(l.lost_gbp_max)   AS lost_gbp
FROM lost_hour l JOIN stations s USING (station_id)
GROUP BY s.zone, l.day_type, l.hour;

-- 10. VAN LIST for operations: where to be, by when, with how many bikes, and where to take them.
CREATE OR REPLACE TABLE van_list AS
WITH windows AS (   -- loss over three hours in a row, for every possible start hour
    SELECT
        station_id, day_type, hour AS from_hour,
        SUM(lost_gbp_max)   OVER w AS lost_gbp,
        SUM(lost_trips_max) OVER w AS lost_trips,
        AVG(empty_share)    OVER w AS empty_share,
        MAX(empty_share)    OVER w AS bad_days     -- roughly how many days it runs empty in this window
    FROM lost_hour
    WINDOW w AS (PARTITION BY station_id, day_type ORDER BY hour ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING)
),
best AS (           -- the worst window per station
    SELECT * FROM windows
    WHERE lost_gbp > 0 AND from_hour BETWEEN 5 AND 21
    QUALIFY ROW_NUMBER() OVER (PARTITION BY station_id, day_type ORDER BY lost_gbp DESC, from_hour) = 1
),
donors AS (         -- nearest station that tends to be full at that time
    SELECT
        b.station_id, b.day_type, n.neighbour_id, n.metres, l.full_share
    FROM best b
    JOIN neighbours n USING (station_id)
    JOIN lost_hour l ON l.station_id = n.neighbour_id AND l.day_type = b.day_type AND l.hour = b.from_hour
    WHERE l.full_share >= 0.15
    QUALIFY ROW_NUMBER() OVER (PARTITION BY b.station_id, b.day_type ORDER BY n.metres) = 1
)
SELECT
    RANK() OVER (PARTITION BY b.day_type ORDER BY b.lost_gbp DESC) AS priority,
    b.day_type, b.station_id, s.name, s.borough, s.zone, s.lat, s.lon,
    b.from_hour, b.from_hour + 3 AS to_hour,
    b.empty_share, b.lost_trips, b.lost_gbp,
    -- lost_trips is an average over good and bad days. The station runs empty on some days only,
    -- so on such a day it needs more: 6 lost trips on average and empty every third day = 18 bikes.
    LEAST(GREATEST(CEIL(b.lost_trips / b.bad_days), 1), s.docks)::INTEGER AS bikes_to_bring,
    ds.name AS take_from, d.metres AS take_from_metres, d.full_share AS take_from_full_share
FROM best b
JOIN stations s USING (station_id)
LEFT JOIN donors d ON d.station_id = b.station_id AND d.day_type = b.day_type
LEFT JOIN stations ds ON ds.station_id = d.neighbour_id;

-- 11. DAILY TRIPS per station for the station managers.
CREATE OR REPLACE TABLE trips_day AS
SELECT start_station_id AS station_id, start_time::DATE AS day,
       COUNT(*) AS trips,
       COUNT(*) FILTER (bike_type = 'ebike') AS ebike_trips,
       SUM(price_gbp) AS revenue
FROM trips WHERE start_station_id IS NOT NULL
GROUP BY ALL;
