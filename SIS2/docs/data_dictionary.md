# Data Dictionary

Source: USGS Earthquake Catalog (FDSN Event Web Service), GeoJSON format.
Documentation: https://earthquake.usgs.gov/fdsnws/event/1/ and
https://earthquake.usgs.gov/data/comcat/data-eventterms.php

## 1. Raw data – `data/raw_data.csv` (one row per GeoJSON feature, values unchanged)

| Field | Type | Kind | Description |
|---|---|---|---|
| id | string | identifier | Unique USGS event id (network code + event code), e.g. `us7000tule` |
| mag | float | numerical | Magnitude of the event |
| magType | string | categorical | Method used to compute magnitude (mb, ml, md, mww, mwr, …) |
| place | string | text | Human-readable location, e.g. `52 km W of Petrolia, CA` |
| time | integer | date/time | Origin time, milliseconds since 1970-01-01 UTC |
| updated | integer | date/time | Last revision time, milliseconds since 1970-01-01 UTC |
| longitude | float | numerical | Decimal degrees, −180…180 |
| latitude | float | numerical | Decimal degrees, −90…90 |
| depth | float | numerical | Hypocentre depth in km (negative = above sea level) |
| felt | integer | numerical | Number of "Did You Feel It?" reports (null = none) |
| cdi | float | numerical | Max community intensity (null for most events; dropped) |
| mmi | float | numerical | Max instrumental intensity (null for most events; dropped) |
| alert | string | categorical | PAGER alert level: green / yellow / orange / red (null = no alert) |
| status | string | categorical | `reviewed` by a seismologist or `automatic` |
| tsunami | integer | categorical | 1 = tsunami-relevant oceanic event, else 0 |
| sig | integer | numerical | Significance 0–1000+ (from magnitude, felt reports, impact) |
| net | string | categorical | Contributing network (us, ak, pr, tx, nc, …) |
| nst | integer | numerical | Number of stations used |
| dmin | float | numerical | Distance to nearest station (degrees) |
| rms | float | numerical | Root-mean-square travel-time residual (s) |
| gap | float | numerical | Largest azimuthal gap between stations (degrees) |
| type | string | categorical | Event type (earthquake, explosion, landslide, …) |
| url | string | text | USGS event page |

## 2. Processed data – SQLite table `earthquakes` (`data/output.db`) / `processed_earthquakes.csv`

| Column | SQLite type | Description | Origin |
|---|---|---|---|
| event_id | TEXT **PRIMARY KEY** | USGS event id | `id` |
| event_time | TEXT (ISO-8601 UTC) | Origin time | `time` converted from ms |
| updated_time | TEXT (ISO-8601 UTC) | Last USGS revision (used for UPSERT) | `updated` |
| event_date | TEXT | `YYYY-MM-DD` | derived |
| event_hour_utc | INTEGER 0–23 | Hour of the day (UTC) | derived |
| weekday | TEXT | Monday … Sunday | derived |
| magnitude | REAL 0–10 | Magnitude (2 decimals) | `mag` |
| mag_type | TEXT | Lower-case magnitude type | `magType` |
| mag_class | TEXT | minor <4, light 4–5, moderate 5–6, strong 6–7, major ≥7 | `np.select` |
| magnitude_zscore | REAL | (M − mean) / std | NumPy |
| depth_km | REAL | Depth in km | `depth` |
| depth_class | TEXT | shallow <70 km, intermediate 70–300 km, deep ≥300 km | `np.select` |
| latitude, longitude | REAL | Epicentre | unchanged |
| hemisphere | TEXT | north / south | `np.where` |
| place | TEXT | Location text (whitespace normalised, null → "Unknown location") | `place` |
| region | TEXT | Normalised region/country (e.g. `CA` → `California`) | regex + mapping |
| distance_from_almaty_km | REAL | Great-circle distance to Almaty (haversine) | NumPy |
| energy_joules | REAL | Radiated energy, log10 E = 1.5 M + 4.8 | NumPy |
| log10_energy | REAL | log10 of energy | NumPy |
| significance | INTEGER ≥0 | USGS significance | `sig` |
| felt_reports | INTEGER | Felt reports (null → 0) | `felt` |
| alert | TEXT | PAGER level, null → `none` | `alert` |
| tsunami | INTEGER 0/1 | Tsunami flag | `tsunami` |
| status | TEXT | reviewed / automatic | `status` |
| event_type | TEXT | always `earthquake` after validation | `type` |
| network | TEXT | Contributing network | `net` |
| station_count | INTEGER | Stations used (null → network median) | `nst` |
| azimuthal_gap | REAL | Degrees (null → network median) | `gap` |
| min_station_dist_deg | REAL | Degrees (null → network median) | `dmin` |
| rms | REAL | Seconds | `rms` |
| url | TEXT | Event page | `url` |

## 3. Table `load_runs`

| Column | Description |
|---|---|
| run_number | Auto-increment id of the load execution |
| loaded_at | UTC timestamp |
| rows_in_file | Rows in `processed_earthquakes.csv` |
| rows_inserted / rows_updated / rows_unchanged | Effect of the UPSERT |
| rows_in_table | Rows in `earthquakes` after the load |
| table_checksum | MD5 of all rows ordered by `event_id` (identical before/after a repeat load = idempotent) |

## 4. Other files

| File | Content |
|---|---|
| `raw_api_response.json` | Original GeoJSON features exactly as returned by the API |
| `consumed_messages.jsonl` | Messages received by the Kafka consumer (+ `_run_id`, `_partition`, `_offset`) |
| `validated_records.csv` | Rows that passed Pandera |
| `invalid_records.csv` | Quarantined rows + `validation_errors` + `_is_test_record` |
| `summary_*.csv` | Filter, groupby, pivot_table and melt results |
| `eda_*.csv`, `analysis_summary.json` | EDA statistics |
| `pipeline_stats.json` | Record counts of every stage |
