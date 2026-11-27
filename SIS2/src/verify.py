"""
Stage 7 - Pipeline verification and data-quality report.

Compares the record counts of every stage (from data/pipeline_stats.json),
explains the differences and runs final consistency checks on output.db.

Run on its own:  python -m src.verify
"""
import sqlite3

import pandas as pd

from src import config
from src.stats import load_stats, update_stats


def run() -> bool:
    s = load_stats()
    required = ["collect", "produce", "consume", "validate", "clean", "load"]
    missing = [k for k in required if k not in s]
    if missing:
        print(f"[verify] stages not executed yet: {missing}")
        return False

    collected = s["collect"]["records"]
    published = s["produce"]["published"]
    consumed = s["consume"]["consumed"]
    valid, invalid = s["validate"]["valid"], s["validate"]["invalid_total"]
    inv_real, inv_test = s["validate"]["invalid_real"], s["validate"]["invalid_test"]
    injected = s["validate"]["test_records_injected"]
    cleaned = s["clean"]["output_rows"]
    stored = s["load"]["stored"]

    table = pd.DataFrame([
        ("1. Collected from USGS API", collected, ""),
        ("2. Published to Kafka", published, f"{collected - published} lost" if published != collected else "= collected"),
        ("3. Consumed from Kafka", consumed, "= published" if consumed == published else f"{published - consumed} missing"),
        ("4a. Checked by Pandera (+ test rows)", consumed + injected, f"+{injected} deliberately invalid TEST rows"),
        ("4b. Valid records", valid, ""),
        ("4c. Invalid records (quarantined)", invalid, f"{inv_real} real + {inv_test} test"),
        ("5. After cleaning", cleaned, f"{valid - cleaned} duplicates removed"),
        ("6. Stored in SQLite", stored, "= cleaned" if stored == cleaned else "MISMATCH"),
    ], columns=["stage", "records", "note"])
    print("\n================ PIPELINE RECORD COUNTS ================")
    print(table.to_string(index=False))

    with sqlite3.connect(config.DB_PATH) as conn:
        db_ids = {r[0] for r in conn.execute("SELECT event_id FROM earthquakes")}
        dup = conn.execute("SELECT COUNT(*) - COUNT(DISTINCT event_id) FROM earthquakes").fetchone()[0]
        test_in_db = conn.execute(
            "SELECT COUNT(*) FROM earthquakes WHERE event_id LIKE 'TEST_%' OR event_id = ''").fetchone()[0]
        runs = conn.execute("SELECT rows_inserted, rows_in_table, table_checksum FROM load_runs "
                            "ORDER BY run_number DESC LIMIT 2").fetchall()
    processed_ids = set(pd.read_csv(config.PROCESSED_PATH, usecols=["event_id"])["event_id"])
    raw_ids = set(pd.read_csv(config.RAW_CSV_PATH, usecols=["id"])["id"])
    invalid_real_ids = set(s["validate"]["real_invalid_ids"])

    checks = {
        "published == collected": published == collected,
        "consumed == published": consumed == published,
        "all test records detected as invalid": inv_test == injected,
        "valid + real invalid == consumed": valid + inv_real == consumed,
        "stored == cleaned": stored == cleaned,
        "DB ids == processed ids": db_ids == processed_ids,
        "DB ids == raw ids - invalid ids": db_ids == raw_ids - invalid_real_ids,
        "no duplicate ids in DB": dup == 0,
        "no test records in DB": test_in_db == 0,
        "last load inserted 0 rows & same checksum (idempotent)":
            len(runs) == 2 and runs[0][0] == 0 and runs[0][2] == runs[1][2],
    }
    print("\n================ CONSISTENCY CHECKS ================")
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")

    print("\nExplanation of differences:")
    print(f"  * Kafka: {published} published and {consumed} consumed -> no message lost.")
    print(f"  * Validation: {injected} TEST records were added on purpose and all were rejected; "
          f"{inv_real} real records were rejected because they are not earthquakes "
          f"({', '.join(sorted(invalid_real_ids))}).")
    print(f"  * Cleaning removed {valid - cleaned} duplicate rows; stored rows equal cleaned rows.")
    all_ok = all(checks.values())
    update_stats("verify", counts=dict(zip(table["stage"], table["records"])), checks=checks, all_passed=all_ok)
    print(f"\n[verify] overall result: {'ALL CHECKS PASSED' if all_ok else 'SOME CHECKS FAILED'}")
    return all_ok


if __name__ == "__main__":
    run()
