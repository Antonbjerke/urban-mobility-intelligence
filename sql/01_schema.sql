-- Tables that are kept between runs. Everything in 04_summary.sql is rebuilt every time.

-- Which files are already loaded, so a new run only reads new files.
CREATE TABLE IF NOT EXISTS loaded_files (
    filename VARCHAR PRIMARY KEY
);

-- Dimension: one row per docking station, always the latest known version.
CREATE TABLE IF NOT EXISTS stations (
    station_id  INTEGER PRIMARY KEY,   -- 1 from 'BikePoints_1'
    terminal    VARCHAR,               -- the station number used in the journey files
    name        VARCHAR,
    lat         DOUBLE,
    lon         DOUBLE,
    docks       INTEGER,
    last_seen   TIMESTAMP,
    borough     VARCHAR,               -- filled in by src/boroughs.py
    zone        VARCHAR                -- central / inner / outer
);

-- Fact: one row per station and snapshot.
CREATE TABLE IF NOT EXISTS station_status (
    station_id  INTEGER,
    ts_utc      TIMESTAMP,
    docks       SMALLINT,
    bikes       SMALLINT,
    ebikes      SMALLINT,
    empty_docks SMALLINT
);

-- Fact: one row per journey.
CREATE TABLE IF NOT EXISTS trips (
    trip_id          BIGINT PRIMARY KEY,
    start_station_id INTEGER,          -- NULL if the station no longer exists
    end_station_id   INTEGER,
    start_time       TIMESTAMP,        -- London time, as in TfL's file
    end_time         TIMESTAMP,
    duration_min     DOUBLE,
    bike_type        VARCHAR,          -- classic / ebike
    price_gbp        DOUBLE
);
