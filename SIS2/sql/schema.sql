-- SIS2 earthquake database schema (SQLite3)

CREATE TABLE IF NOT EXISTS earthquakes (
    event_id                TEXT    PRIMARY KEY,                 -- USGS event id (unique)
    event_time              TEXT    NOT NULL,                    -- ISO-8601 UTC
    updated_time            TEXT    NOT NULL,                    -- ISO-8601 UTC, last USGS revision
    event_date              TEXT    NOT NULL,                    -- YYYY-MM-DD
    event_hour_utc          INTEGER NOT NULL CHECK (event_hour_utc BETWEEN 0 AND 23),
    weekday                 TEXT    NOT NULL,
    magnitude               REAL    NOT NULL CHECK (magnitude BETWEEN 0 AND 10),
    mag_type                TEXT    NOT NULL,
    mag_class               TEXT    NOT NULL,
    magnitude_zscore        REAL,
    depth_km                REAL    NOT NULL,
    depth_class             TEXT    NOT NULL CHECK (depth_class IN ('shallow','intermediate','deep')),
    latitude                REAL    NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude               REAL    NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    hemisphere              TEXT    NOT NULL,
    place                   TEXT    NOT NULL,
    region                  TEXT    NOT NULL,
    distance_from_almaty_km REAL    NOT NULL,
    energy_joules           REAL    NOT NULL,
    log10_energy            REAL    NOT NULL,
    significance            INTEGER NOT NULL CHECK (significance >= 0),
    felt_reports            INTEGER NOT NULL DEFAULT 0,
    alert                   TEXT    NOT NULL DEFAULT 'none',
    tsunami                 INTEGER NOT NULL CHECK (tsunami IN (0, 1)),
    status                  TEXT    NOT NULL,
    event_type              TEXT    NOT NULL,
    network                 TEXT    NOT NULL,
    station_count           INTEGER,
    azimuthal_gap           REAL,
    min_station_dist_deg    REAL,
    rms                     REAL,
    url                     TEXT
);

CREATE INDEX IF NOT EXISTS idx_earthquakes_time   ON earthquakes (event_time);
CREATE INDEX IF NOT EXISTS idx_earthquakes_region ON earthquakes (region);

-- one row per execution of the loading stage (evidence for idempotency)
CREATE TABLE IF NOT EXISTS load_runs (
    run_number       INTEGER PRIMARY KEY AUTOINCREMENT,
    loaded_at        TEXT    NOT NULL,
    rows_in_file     INTEGER NOT NULL,
    rows_inserted    INTEGER NOT NULL,
    rows_updated     INTEGER NOT NULL,
    rows_unchanged   INTEGER NOT NULL,
    rows_in_table    INTEGER NOT NULL,
    table_checksum   TEXT    NOT NULL
);
