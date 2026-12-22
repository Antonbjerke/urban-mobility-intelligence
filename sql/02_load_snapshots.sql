-- Raw -> clean for one batch of snapshot files.
-- DuckDB reads the compressed JSON directly. $files is a list of file names.

CREATE OR REPLACE TEMP TABLE batch AS
WITH raw AS (
    SELECT
        strptime(regexp_extract(filename, '(\d{4}-\d{2}-\d{2}_\d{4})', 1), '%Y-%m-%d_%H%M') AS ts_utc,
        id, commonName, lat, lon,
        map_from_entries(additionalProperties) AS props      -- a lookup: props['NbBikes']
    FROM read_json(
        $files,
        filename = true,
        format = 'array',
        maximum_object_size = 50000000,
        columns = {
            id: 'VARCHAR', commonName: 'VARCHAR', lat: 'DOUBLE', lon: 'DOUBLE',
            additionalProperties: 'STRUCT(key VARCHAR, value VARCHAR)[]'
        }
    )
),
clean AS (
    SELECT
        replace(id, 'BikePoints_', '')::INTEGER AS station_id,
        props['TerminalName']                   AS terminal,
        -- 'River Street , Clerkenwell' -> 'River Street, Clerkenwell'
        regexp_replace(trim(commonName), '\s*,\s*', ', ', 'g') AS name,
        lat, lon, ts_utc,
        TRY_CAST(props['NbDocks'] AS SMALLINT)      AS docks,
        TRY_CAST(props['NbBikes'] AS SMALLINT)      AS bikes,
        TRY_CAST(props['NbEBikes'] AS SMALLINT)     AS ebikes,
        TRY_CAST(props['NbEmptyDocks'] AS SMALLINT) AS empty_docks
    FROM raw
)
-- Impossible values are left out, with the same rule as in the collector.
SELECT * FROM clean
WHERE docks > 0 AND bikes BETWEEN 0 AND docks AND empty_docks >= 0
  AND lat IS NOT NULL AND lon IS NOT NULL;

INSERT INTO station_status
SELECT station_id, ts_utc, docks, bikes, ebikes, empty_docks FROM batch;

-- Keep the newest version of every station.
INSERT INTO stations (station_id, terminal, name, lat, lon, docks, last_seen)
SELECT station_id, terminal, name, lat, lon, docks, ts_utc
FROM batch
QUALIFY ROW_NUMBER() OVER (PARTITION BY station_id ORDER BY ts_utc DESC) = 1
ON CONFLICT (station_id) DO UPDATE SET
    terminal = excluded.terminal, name = excluded.name,
    lat = excluded.lat, lon = excluded.lon,
    docks = excluded.docks, last_seen = excluded.last_seen
WHERE excluded.last_seen >= stations.last_seen;
