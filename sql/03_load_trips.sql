-- Raw -> clean for one TfL journey file ($file).

CREATE OR REPLACE TEMP TABLE trip_batch AS
SELECT
    "Number"::BIGINT                        AS trip_id,
    "Start station number"                  AS start_terminal,
    regexp_replace(trim("Start station"), '\s*,\s*', ', ', 'g') AS start_name,
    "End station number"                    AS end_terminal,
    regexp_replace(trim("End station"), '\s*,\s*', ', ', 'g')   AS end_name,
    "Start date"::TIMESTAMP                 AS start_time,
    TRY_CAST("End date" AS TIMESTAMP)       AS end_time,
    "Total duration (ms)"::BIGINT / 60000.0 AS duration_min,
    CASE WHEN "Bike model" ILIKE '%EBIKE%' THEN 'ebike' ELSE 'classic' END AS bike_type
FROM read_csv($file, all_varchar = true, header = true);

-- Some stations got a new terminal number in the November 2026 migration
-- ('000959' became 'STAT-0195'), so match on number first and on name second.
CREATE OR REPLACE TEMP TABLE station_lookup AS
SELECT terminal AS station_key, station_id FROM stations
UNION ALL
SELECT name, MAX(station_id) FROM stations GROUP BY name;

INSERT INTO trips
SELECT
    t.trip_id,
    COALESCE(s1.station_id, s2.station_id),
    COALESCE(e1.station_id, e2.station_id),
    t.start_time, t.end_time, t.duration_min, t.bike_type,
    -- every started 30-minute period is charged
    GREATEST(CEIL(t.duration_min / 30.0), 1)
        * CASE t.bike_type WHEN 'ebike' THEN getvariable('price_ebike')
                           ELSE getvariable('price_classic') END
FROM trip_batch t
LEFT JOIN station_lookup s1 ON s1.station_key = t.start_terminal
LEFT JOIN station_lookup s2 ON s2.station_key = t.start_name
LEFT JOIN station_lookup e1 ON e1.station_key = t.end_terminal
LEFT JOIN station_lookup e2 ON e2.station_key = t.end_name
WHERE t.duration_min <= 24 * 60                       -- longer = lost bike, not a trip
  AND NOT (t.duration_min < 2 AND t.start_name = t.end_name)  -- faulty bike put straight back
ON CONFLICT DO NOTHING;
