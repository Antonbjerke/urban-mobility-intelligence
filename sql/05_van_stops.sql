-- What do TfL's own vans do today? The live feed does not say, but a van moves many bikes at once.

-- 1. CUSTOMERS move many bikes at once too: friends who ride together, or a train that has just come in. How many bikes
--    came or went in five minutes at every station last year? The journey files have customers only, no vans.
CREATE OR REPLACE TEMP TABLE customer_jumps AS
WITH moves AS (
    SELECT start_station_id AS station_id, start_time AS moment, -1 AS bikes FROM trips
    UNION ALL
    SELECT end_station_id, end_time, 1 FROM trips
)
SELECT station_id, time_bucket(INTERVAL 5 MINUTE, moment) AS slot, SUM(bikes) AS bikes
FROM moves WHERE station_id IS NOT NULL
GROUP BY ALL;

CREATE OR REPLACE TEMP TABLE most_by_customers AS
SELECT station_id, MAX(bikes) AS most_in, MAX(-bikes) AS most_out FROM customer_jumps GROUP BY station_id;

-- 2. JUMPS: at least five bikes more or fewer than five minutes ago, and more than customers ever managed there.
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
LEFT JOIN most_by_customers USING (station_id)
WHERE ts_utc - last_ts <= INTERVAL 6 MINUTE
  AND docks = last_docks                                -- a rebuilt station is not a van
  AND abs(bikes - last_bikes) >= 5
  AND abs(bikes - last_bikes) > COALESCE(CASE WHEN bikes > last_bikes THEN most_in ELSE most_out END, 0);

-- 3. STOPS: loading a van can take longer than five minutes, so jumps close after each other are one stop.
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

-- 4. WERE THE BIKES NEEDED? If ten bikes arrive and the station never has fewer than six within a day,
--    six of them were not needed: customers would not have found it empty without them.
--    When a van comes to collect bikes, the counting stops: what it takes away was not needed there either.
CREATE OR REPLACE TABLE van_stops AS
WITH followed AS (
    SELECT *, LEAST(finished + INTERVAL 24 HOUR,
                    COALESCE(MIN(started) FILTER (action = 'pick up') OVER later, TIMESTAMP '2100-01-01')) AS until
    FROM stops
    WHERE bikes > 0
    WINDOW later AS (PARTITION BY station_id ORDER BY started ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING)
),
lowest AS (
    SELECT f.station_id, f.finished, MIN(s.bikes) AS bikes
    FROM followed f
    JOIN station_status s
      ON s.station_id = f.station_id AND s.ts_utc > f.finished AND s.ts_utc < f.until
     AND s.bikes + s.empty_docks > 0                    -- closed is not the same as empty
    WHERE f.action = 'drop off'
    GROUP BY ALL
)
SELECT
    f.* EXCLUDE (until),
    CASE WHEN f.action = 'drop off' THEN GREATEST(0, f.bikes - COALESCE(l.bikes, f.bikes)) END AS needed
FROM followed f
LEFT JOIN lowest l ON f.action = 'drop off' AND l.station_id = f.station_id AND l.finished = f.finished;
