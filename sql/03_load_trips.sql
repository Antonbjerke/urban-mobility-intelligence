-- Raw -> clean: TfL's journey files ($files is a list of file names).
-- Loaded again on every run, because the matching depends on the newest list of stations.

-- 'River Street , Clerkenwell' -> 'River Street, Clerkenwell'. A few names also end in '_OLD'.
CREATE OR REPLACE TEMP MACRO clean_name(name) AS
    regexp_replace(regexp_replace(trim(name), '\s*,\s*', ', ', 'g'), '_OLD$', '');

CREATE OR REPLACE TEMP TABLE journeys AS
SELECT
    "Number"::BIGINT                        AS trip_id,
    "Bike number"                           AS bike,
    "Start station number"                  AS start_terminal,
    clean_name("Start station")             AS start_name,
    "End station number"                    AS end_terminal,
    clean_name("End station")               AS end_name,
    "Start date"::TIMESTAMP                 AS start_time,       -- London time, as in TfL's file
    "End date"::TIMESTAMP                   AS end_time,
    "Total duration (ms)"::BIGINT / 60000.0 AS duration_min,
    CASE WHEN "Bike model" ILIKE '%EBIKE%' THEN 'ebike' ELSE 'classic' END AS bike_type
FROM read_csv($files, all_varchar = true, header = true);

-- Which station is it today? Match on number first and on name second:
--   * some stations got a new number in the November 2026 migration ('000959' became 'STAT-0195')
--   * two old numbers were given to new stations in another part of London, so a number
--     only counts if the area after the comma is the same ('Harriet Street, Knightsbridge')
CREATE OR REPLACE TEMP TABLE station_lookup AS
WITH old AS (
    SELECT DISTINCT start_terminal AS terminal, start_name AS name FROM journeys
    UNION
    SELECT DISTINCT end_terminal, end_name FROM journeys
)
SELECT old.terminal, old.name, COALESCE(by_number.station_id, by_name.station_id) AS station_id
FROM old
LEFT JOIN stations by_number ON by_number.terminal = old.terminal
    AND split_part(by_number.name, ', ', -1) = split_part(old.name, ', ', -1)
LEFT JOIN (SELECT name, MAX(station_id) AS station_id FROM stations GROUP BY name) by_name
    ON by_name.name = old.name;

-- Fact: one row per journey.
CREATE OR REPLACE TABLE trips AS
SELECT
    j.trip_id,
    j.bike,
    s.station_id AS start_station_id,       -- NULL if the station no longer exists
    e.station_id AS end_station_id,
    j.start_time, j.end_time, j.duration_min, j.bike_type
FROM journeys j
LEFT JOIN station_lookup s ON s.terminal = j.start_terminal AND s.name = j.start_name
LEFT JOIN station_lookup e ON e.terminal = j.end_terminal AND e.name = j.end_name
WHERE j.duration_min <= 24 * 60                                    -- longer = lost bike, not a trip
  AND NOT (j.duration_min < 2 AND j.start_name = j.end_name);      -- faulty bike put straight back
