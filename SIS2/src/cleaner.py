"""
Stage 4 - Cleaning and transformation with pandas and NumPy.

Input : data/validated_records.csv (only Pandera-valid, non-test rows)
Output: data/processed_earthquakes.csv  (ready for SQLite)
        data/summary_*.csv               (groupby / reshaping results)

Steps (and why):
  1. drop Kafka/technical columns     - not part of the event data
  2. missing values                   - alert/felt are null when "none"; quality
                                        metrics need a value for analysis
  3. duplicates                       - Kafka is at-least-once and APIs can
                                        repeat events across pages
  4. data types                       - datetimes, ints, booleans, categories
  5. text normalisation               - consistent region names for grouping
  6. NumPy feature engineering        - energy, depth class, distance, z-score
  7. filtering (multiple conditions)  - strong shallow reviewed events
  8. groupby + aggregation            - region / depth-class statistics
  9. reshaping (pivot_table + melt)   - weekday x magnitude-class table

Run on its own:  python -m src.cleaner
"""
import re

import numpy as np
import pandas as pd

from src import config
from src.stats import update_stats

US_STATES = {
    "AK": "Alaska", "AZ": "Arizona", "CA": "California", "CO": "Colorado", "HI": "Hawaii",
    "ID": "Idaho", "KS": "Kansas", "MT": "Montana", "NM": "New Mexico", "NV": "Nevada",
    "OK": "Oklahoma", "OR": "Oregon", "TX": "Texas", "UT": "Utah", "WA": "Washington",
    "WY": "Wyoming", "B.C.": "British Columbia", "MX": "Mexico",
}
REGION_ALIASES = {"Fiji Islands": "Fiji", "Mariana Islands": "Northern Mariana Islands",
                  "Timor Leste": "Timor-Leste", "Federated States of Micronesia": "Micronesia",
                  "Southeastern Alaska": "Alaska", "Gulf of Alaska": "Alaska",
                  "Aleutian Islands": "Alaska", "Unknown location": "Unknown"}
ALMATY_LAT, ALMATY_LON = 43.2389, 76.8897   # reference point for the distance feature
EARTH_RADIUS_KM = 6371.0
TECHNICAL_COLUMNS = ["_run_id", "_produced_at", "_partition", "_offset", "_is_test_record",
                     "time", "updated", "cdi", "mmi"]


def normalise_region(place) -> str:
    """'52 km W of Petrolia, CA' -> 'California'; 'Japan region' -> 'Japan'."""
    if not isinstance(place, str) or not place.strip():
        return "Unknown"
    text = re.sub(r"\s+", " ", place).strip()
    region = text.split(",")[-1].strip()                 # part after the last comma
    region = re.sub(r"^\d+(\.\d+)?\s*km\s+[NSEW]{1,3}\s+of\s+", "", region)  # no comma case
    # 'south of the Fiji Islands' -> 'Fiji Islands' (only when followed by "of",
    # so real names like 'South Sandwich Islands' are kept)
    region = re.sub(r"^(?:(?:south|north)(?:east|west)?|east|west|off the coast|near the coast)\s+of\s+(?:the\s+)?",
                    "", region, flags=re.IGNORECASE)
    region = re.sub(r"\s+region$", "", region, flags=re.IGNORECASE)
    region = US_STATES.get(region, region)
    region = REGION_ALIASES.get(region, region)
    return region[:1].upper() + region[1:] if region else "Unknown"


def haversine_km(lat1, lon1, lat2, lon2):
    """Vectorised great-circle distance with NumPy."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(a))


def clean(df: pd.DataFrame, log: dict) -> pd.DataFrame:
    df = df.copy()
    log["input_rows"] = len(df)

    # 1. technical columns ------------------------------------------------
    df = df.drop(columns=[c for c in TECHNICAL_COLUMNS if c in df.columns])

    # 2. missing values ---------------------------------------------------
    log["missing_before"] = {k: int(v) for k, v in df.isna().sum().items() if v > 0}
    df["alert"] = df["alert"].fillna("none")          # no PAGER alert issued
    df["felt"] = df["felt"].fillna(0)                 # no "Did You Feel It?" reports
    for col in ["gap", "dmin", "nst", "rms"]:         # network-specific quality metrics
        df[col] = df[col].fillna(df.groupby("net")[col].transform("median"))
        df[col] = df[col].fillna(df[col].median())
    df["place"] = df["place"].fillna("Unknown location")
    log["missing_after"] = {k: int(v) for k, v in df.isna().sum().items() if v > 0}

    # 3. duplicates -------------------------------------------------------
    df["updated_time"] = pd.to_datetime(df["updated_time"], utc=True, format="ISO8601")
    df["event_time"] = pd.to_datetime(df["event_time"], utc=True, format="ISO8601")
    log["duplicate_ids"] = int(df["id"].duplicated().sum())
    df = df.sort_values("updated_time").drop_duplicates("id", keep="last")   # keep newest version
    # same physical event reported twice (same second + same rounded location)
    physical_key = pd.DataFrame({"t": df["event_time"].dt.floor("s"),
                                 "lat": df["latitude"].round(2), "lon": df["longitude"].round(2)})
    physical_dup = physical_key.duplicated(keep="first")
    log["duplicate_physical_events"] = int(physical_dup.sum())
    df = df.loc[~physical_dup]
    log["rows_after_dedup"] = len(df)

    # 4. data types -------------------------------------------------------
    df = df.rename(columns={"id": "event_id", "mag": "magnitude", "magType": "mag_type",
                            "depth": "depth_km", "net": "network", "type": "event_type",
                            "sig": "significance", "nst": "station_count", "gap": "azimuthal_gap",
                            "dmin": "min_station_dist_deg", "felt": "felt_reports"})
    for col in ["significance", "station_count", "felt_reports"]:
        df[col] = df[col].round().astype("int64")
    df["tsunami"] = df["tsunami"].astype("int64").astype(bool)
    df["magnitude"] = df["magnitude"].astype("float64").round(2)

    # 5. text normalisation ----------------------------------------------
    for col in ["mag_type", "network", "status", "alert", "event_type"]:
        df[col] = df[col].astype(str).str.strip().str.lower()
    df["place"] = df["place"].astype(str).str.replace(r"\s+", " ", regex=True).str.strip()
    df["region"] = df["place"].map(normalise_region)
    log["distinct_regions"] = int(df["region"].nunique())

    # 6. NumPy feature engineering ---------------------------------------
    # Gutenberg-Richter energy: log10(E[J]) = 1.5*M + 4.8
    df["energy_joules"] = np.power(10.0, 1.5 * df["magnitude"].to_numpy() + 4.8)
    df["log10_energy"] = np.log10(df["energy_joules"]).round(3)
    df["depth_class"] = np.select(
        [df["depth_km"] < 70, df["depth_km"] < 300], ["shallow", "intermediate"], default="deep")
    df["mag_class"] = np.select(
        [df["magnitude"] < 4, df["magnitude"] < 5, df["magnitude"] < 6, df["magnitude"] < 7],
        ["minor", "light", "moderate", "strong"], default="major")
    df["distance_from_almaty_km"] = haversine_km(
        df["latitude"].to_numpy(), df["longitude"].to_numpy(), ALMATY_LAT, ALMATY_LON).round(1)
    mag = df["magnitude"].to_numpy()
    df["magnitude_zscore"] = np.round((mag - np.mean(mag)) / np.std(mag), 3)
    df["hemisphere"] = np.where(df["latitude"] >= 0, "north", "south")

    # date parts for analysis
    df["event_date"] = df["event_time"].dt.strftime("%Y-%m-%d")
    df["event_hour_utc"] = df["event_time"].dt.hour.astype("int64")
    df["weekday"] = df["event_time"].dt.day_name()

    for col in ["mag_type", "network", "status", "alert", "depth_class", "mag_class", "region",
                "hemisphere", "weekday", "event_type"]:
        df[col] = df[col].astype("category")

    df = df.sort_values("event_time").reset_index(drop=True)
    log["output_rows"] = len(df)
    return df


def transformations(df: pd.DataFrame, log: dict) -> None:
    """Filtering, GroupBy and reshaping on the processed data."""
    # 7. filtering with multiple conditions
    strong_shallow = df[(df["magnitude"] >= 5.0) & (df["depth_km"] < 70) & (df["status"] == "reviewed")]
    log["filter_strong_shallow_reviewed"] = len(strong_shallow)
    strong_shallow.to_csv(config.DATA_DIR / "summary_filter_strong_shallow.csv", index=False)

    # 8. groupby + aggregation
    by_region = (df.groupby("region", observed=True)
                   .agg(events=("event_id", "count"), mean_mag=("magnitude", "mean"),
                        max_mag=("magnitude", "max"), mean_depth_km=("depth_km", "mean"),
                        total_energy_j=("energy_joules", "sum"))
                   .sort_values("events", ascending=False).round(2))
    by_region.to_csv(config.DATA_DIR / "summary_by_region.csv")
    by_depth = (df.groupby("depth_class", observed=True)
                  .agg(events=("event_id", "count"), mean_mag=("magnitude", "mean"),
                       median_mag=("magnitude", "median"), std_mag=("magnitude", "std"),
                       max_mag=("magnitude", "max")).round(3))
    by_depth.to_csv(config.DATA_DIR / "summary_by_depth_class.csv")
    log["top_regions"] = by_region["events"].head(5).to_dict()

    # 9. reshaping: pivot_table (wide) and melt (back to long)
    weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    pivot = pd.pivot_table(df, index="weekday", columns="mag_class", values="event_id",
                           aggfunc="count", fill_value=0, observed=False).reindex(weekdays)
    pivot = pivot[[c for c in ["minor", "light", "moderate", "strong", "major"] if c in pivot.columns]]
    pivot.to_csv(config.DATA_DIR / "summary_pivot_weekday_magclass.csv")
    long_format = pivot.reset_index().melt(id_vars="weekday", var_name="mag_class", value_name="events")
    long_format.to_csv(config.DATA_DIR / "summary_melt_weekday_magclass.csv", index=False)
    log["pivot_shape"] = list(pivot.shape)
    log["melt_shape"] = list(long_format.shape)

    print("[cleaner] filter M>=5 & depth<70 & reviewed:", len(strong_shallow), "events")
    print("[cleaner] groupby depth_class:\n", by_depth.to_string())
    print("[cleaner] top regions:\n", by_region.head(8).to_string())
    print("[cleaner] pivot weekday x mag_class:\n", pivot.to_string())


def run() -> pd.DataFrame:
    if not config.VALID_PATH.exists():
        raise FileNotFoundError("validated_records.csv missing - run the validator first")
    df = pd.read_csv(config.VALID_PATH)
    log = {}
    processed = clean(df, log)
    transformations(processed, log)
    out = processed.copy()
    out["event_time"] = out["event_time"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    out["updated_time"] = out["updated_time"].dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    out.to_csv(config.PROCESSED_PATH, index=False)
    print(f"[cleaner] {log['input_rows']} rows in -> {log['output_rows']} rows out "
          f"(duplicate ids: {log['duplicate_ids']}, duplicate physical events: {log['duplicate_physical_events']})")
    print(f"[cleaner] missing before: {log['missing_before']}")
    print(f"[cleaner] missing after : {log['missing_after']}")
    update_stats("clean", **log)
    return processed


if __name__ == "__main__":
    run()
