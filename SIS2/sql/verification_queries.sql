-- name: total_rows
SELECT COUNT(*) AS total_rows FROM earthquakes;

-- name: duplicate_event_ids (must return no rows)
SELECT event_id, COUNT(*) AS n FROM earthquakes GROUP BY event_id HAVING COUNT(*) > 1;

-- name: null_required_fields (must be 0)
SELECT SUM(event_time IS NULL) + SUM(magnitude IS NULL) + SUM(latitude IS NULL)
     + SUM(longitude IS NULL) + SUM(depth_km IS NULL) AS null_required_values
FROM earthquakes;

-- name: date_range_and_magnitude_range
SELECT MIN(event_time) AS first_event, MAX(event_time) AS last_event,
       MIN(magnitude) AS min_mag, MAX(magnitude) AS max_mag, ROUND(AVG(magnitude), 3) AS avg_mag
FROM earthquakes;

-- name: test_records_in_db (must be 0)
SELECT COUNT(*) AS test_records FROM earthquakes WHERE event_id LIKE 'TEST_%' OR event_id = '';

-- name: non_earthquake_events_in_db (must be 0)
SELECT COUNT(*) AS non_earthquakes FROM earthquakes WHERE event_type <> 'earthquake';

-- name: events_by_depth_class
SELECT depth_class, COUNT(*) AS events, ROUND(AVG(magnitude), 2) AS avg_mag,
       ROUND(AVG(depth_km), 1) AS avg_depth_km
FROM earthquakes GROUP BY depth_class ORDER BY events DESC;

-- name: top_10_regions
SELECT region, COUNT(*) AS events, ROUND(AVG(magnitude), 2) AS avg_mag, MAX(magnitude) AS max_mag
FROM earthquakes GROUP BY region ORDER BY events DESC LIMIT 10;

-- name: strongest_5_events
SELECT event_id, event_time, magnitude, depth_km, place, alert, tsunami
FROM earthquakes ORDER BY magnitude DESC LIMIT 5;

-- name: load_history
SELECT run_number, loaded_at, rows_in_file, rows_inserted, rows_updated, rows_unchanged,
       rows_in_table, table_checksum
FROM load_runs ORDER BY run_number;
