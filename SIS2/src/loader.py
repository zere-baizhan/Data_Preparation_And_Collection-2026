"""
Stage 5 - Storage in SQLite3 (idempotent).

* Table `earthquakes` has event_id as PRIMARY KEY (no duplicates possible).
* Rows are written with an UPSERT:
      INSERT ... ON CONFLICT(event_id) DO UPDATE ... WHERE excluded.updated_time > earthquakes.updated_time
  -> a new event is inserted, a newer USGS revision replaces the old one,
     the same row loaded again changes nothing.
* Every execution is logged in `load_runs` with a checksum of the whole
  table, so two runs on the same data can be compared.

Run on its own:              python -m src.loader
Idempotency demonstration:   python -m src.loader --twice
"""
import argparse
import hashlib
import sqlite3
from datetime import datetime, timezone

import pandas as pd

from src import config
from src.stats import update_stats

COLUMNS = ["event_id", "event_time", "updated_time", "event_date", "event_hour_utc", "weekday",
           "magnitude", "mag_type", "mag_class", "magnitude_zscore", "depth_km", "depth_class",
           "latitude", "longitude", "hemisphere", "place", "region", "distance_from_almaty_km",
           "energy_joules", "log10_energy", "significance", "felt_reports", "alert", "tsunami",
           "status", "event_type", "network", "station_count", "azimuthal_gap",
           "min_station_dist_deg", "rms", "url"]


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH)
    conn.executescript((config.SQL_DIR / "schema.sql").read_text())
    return conn


def table_checksum(conn: sqlite3.Connection) -> str:
    """MD5 over every stored row in primary-key order."""
    digest = hashlib.md5()
    for row in conn.execute(f"SELECT {', '.join(COLUMNS)} FROM earthquakes ORDER BY event_id"):
        digest.update(repr(row).encode("utf-8"))
    return digest.hexdigest()


def read_processed() -> pd.DataFrame:
    if not config.PROCESSED_PATH.exists():
        raise FileNotFoundError("processed_earthquakes.csv missing - run the cleaner first")
    df = pd.read_csv(config.PROCESSED_PATH)
    df["tsunami"] = df["tsunami"].astype(bool).astype(int)
    df = df[COLUMNS]
    return df.astype(object).where(df.notna(), None)


def load(conn: sqlite3.Connection, df: pd.DataFrame) -> dict:
    count_before = conn.execute("SELECT COUNT(*) FROM earthquakes").fetchone()[0]
    changes_before = conn.total_changes
    placeholders = ", ".join("?" for _ in COLUMNS)
    update_set = ", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c != "event_id")
    sql = (f"INSERT INTO earthquakes ({', '.join(COLUMNS)}) VALUES ({placeholders}) "
           f"ON CONFLICT(event_id) DO UPDATE SET {update_set} "
           f"WHERE excluded.updated_time > earthquakes.updated_time")
    try:
        with conn:   # one transaction: all rows or nothing
            conn.executemany(sql, df.itertuples(index=False, name=None))
    except sqlite3.Error as exc:
        raise RuntimeError(f"database load failed and was rolled back: {exc}") from exc

    count_after = conn.execute("SELECT COUNT(*) FROM earthquakes").fetchone()[0]
    written = conn.total_changes - changes_before
    inserted = count_after - count_before
    updated = written - inserted
    result = {
        "rows_in_file": len(df), "rows_inserted": inserted, "rows_updated": updated,
        "rows_unchanged": len(df) - inserted - updated, "rows_in_table": count_after,
        "table_checksum": table_checksum(conn),
    }
    with conn:
        conn.execute(
            "INSERT INTO load_runs (loaded_at, rows_in_file, rows_inserted, rows_updated, "
            "rows_unchanged, rows_in_table, table_checksum) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"), *result.values()))
    return result


def run_verification_queries(conn: sqlite3.Connection) -> dict:
    """Execute every query in sql/verification_queries.sql and print the result."""
    results = {}
    blocks = (config.SQL_DIR / "verification_queries.sql").read_text().split("-- name: ")[1:]
    for block in blocks:
        name, query = block.split("\n", 1)
        frame = pd.read_sql_query(query.strip().rstrip(";"), conn)
        results[name.strip()] = frame
        print(f"\n[sql] {name.strip()}\n{frame.to_string(index=False) if len(frame) else '(no rows)'}")
    return results


def run(times: int = 1) -> list:
    df = read_processed()
    conn = connect()
    runs = []
    try:
        for attempt in range(1, times + 1):
            result = load(conn, df)
            runs.append(result)
            print(f"[loader] load #{attempt}: {result}")
        if times > 1:
            same_count = len({r['rows_in_table'] for r in runs}) == 1
            same_sum = len({r['table_checksum'] for r in runs}) == 1
            print(f"[loader] idempotency check -> same row count: {same_count}, "
                  f"same checksum: {same_sum}, rows inserted on repeat: {runs[-1]['rows_inserted']}")
        verification = run_verification_queries(conn)
        stored = int(verification["total_rows"].iloc[0, 0])
        dup = len(verification["duplicate_event_ids (must return no rows)"])
        print(f"\n[loader] processed records: {len(df)} | stored records: {stored} | "
              f"duplicate ids in DB: {dup}")
        update_stats("load", db=str(config.DB_PATH.name), processed=len(df), stored=stored,
                     duplicate_ids_in_db=dup, runs=runs,
                     idempotent=(times > 1 and runs[0]["table_checksum"] == runs[-1]["table_checksum"]
                                 and runs[-1]["rows_inserted"] == 0))
    finally:
        conn.close()
    return runs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load processed earthquakes into SQLite")
    parser.add_argument("--twice", action="store_true", help="run the load twice (idempotency test)")
    args = parser.parse_args()
    run(times=2 if args.twice else 1)
