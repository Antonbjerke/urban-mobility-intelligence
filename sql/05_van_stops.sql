-- What do TfL's own vans do today? The live feed does not say, but a van moves many bikes at once.

-- 1. JUMPS: at least five bikes more or fewer than five minutes ago, and far more than customers explain.
--    Customers come at random: with 9 trips expected, 3 more or fewer is a normal difference (the square root).
--    Four times that difference almost never happens by chance.
CREATE OR REPLACE TEMP TABLE jumps AS
WITH steps AS (
    SELECT
        s.station_id, s.ts_utc, s.ts_london, s.day_type, s.hour, s.docks, s.bikes,
        LAG(s.ts_utc)   OVER w AS last_ts,
        LAG(s.docks)    OVER w AS last_docks,
        LAG(s.bikes)    OVER w AS last_bikes,
        LAG(s.bikes, 2) OVER w AS bikes_before,         -- one step earlier: the van may have come just before a snapshot
        LEAD(s.bikes)   OVER w AS bikes_after
    FROM station_state s
    WHERE s.state <> 'OUT_OF_SERVICE'
    WINDOW w AS (PARTITION BY s.station_id ORDER BY s.ts_utc)
)
SELECT
    station_id, ts_utc, ts_london, day_type, hour,
    CASE WHEN bikes > last_bikes THEN 'drop off' ELSE 'pick up' END AS action,
    COALESCE(bikes_before, last_bikes) AS bikes_before,
    COALESCE(bikes_after, bikes)       AS bikes_after
FROM steps
LEFT JOIN demand_hour d USING (station_id, day_type, hour)
WHERE ts_utc - last_ts <= INTERVAL 6 MINUTE
  AND docks = last_docks                                -- a rebuilt station is not a van
  AND abs(bikes - last_bikes) >= 5
  AND abs(bikes - last_bikes - COALESCE(trips_in - trips_out, 0) / 12)
      >= 4 * sqrt(COALESCE(trips_in + trips_out, 0) / 12);

-- 2. STOPS: loading a van can take longer than five minutes, so jumps close after each other are one stop.
--    Every jump more than 15 minutes after the last one starts a new stop. The running total of
--    those starts gives all jumps in the same stop the same number.
CREATE OR REPLACE TEMP TABLE stops AS
WITH marked AS (
    SELECT *, CASE WHEN ts_utc - LAG(ts_utc) OVER w <= INTERVAL 15 MINUTE THEN 0 ELSE 1 END AS new_stop
    FROM jumps
    WINDOW w AS (PARTITION BY station_id, action ORDER BY ts_utc)
),
numbered AS (
    SELECT *, SUM(new_stop) OVER (PARTITION BY station_id, action ORDER BY ts_utc) AS stop_number
    FROM marked
)
SELECT
    station_id, action,
    MIN(ts_utc) AS started, MAX(ts_utc) AS finished,
    arg_max(ts_london, ts_utc) AS ts_london, ANY_VALUE(day_type) AS day_type, arg_max(hour, ts_utc) AS hour,
    arg_min(bikes_before, ts_utc) AS bikes_before,
    abs(arg_max(bikes_after, ts_utc) - arg_min(bikes_before, ts_utc)) AS bikes
FROM numbered
GROUP BY station_id, action, stop_number;

-- 3. WERE THE BIKES NEEDED? If ten bikes arrive and the station never has fewer than six before the next van comes,
--    six of them were never needed: it would not have run out without them. Followed for three hours and for one day.
CREATE OR REPLACE TABLE van_stops AS
WITH until_next AS (
    SELECT *, COALESCE(LEAD(started) OVER (PARTITION BY station_id ORDER BY started), TIMESTAMP '2100-01-01') AS next_van
    FROM stops WHERE bikes > 0
),
lowest AS (
    SELECT v.station_id, v.action, v.finished,
           MIN(s.bikes) FILTER (s.ts_utc <= v.finished + INTERVAL 3 HOUR) AS lowest_3h,
           MIN(s.bikes)                                                   AS lowest_day
    FROM until_next v
    JOIN station_status s
      ON s.station_id = v.station_id
     AND s.ts_utc > v.finished AND s.ts_utc < v.next_van AND s.ts_utc <= v.finished + INTERVAL 24 HOUR
     AND s.bikes + s.empty_docks > 0                    -- closed is not the same as empty
    WHERE v.action = 'drop off'
    GROUP BY ALL
)
SELECT
    v.* EXCLUDE (next_van),
    CASE WHEN v.action = 'drop off' THEN GREATEST(0, v.bikes - l.lowest_3h)  END AS needed_3h,
    CASE WHEN v.action = 'drop off' THEN GREATEST(0, v.bikes - l.lowest_day) END AS needed_day
FROM until_next v
LEFT JOIN lowest l USING (station_id, action, finished);
