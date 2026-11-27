"""
Stage 3 - Data validation with Pandera (before cleaning/transformation).

Input : records received by the Kafka consumer (data/consumed_messages.jsonl)
Output: data/validated_records.csv  - rows that passed every rule
        data/invalid_records.csv    - quarantined rows + the rules they broke

Handling strategy for invalid data: QUARANTINE. Invalid rows are removed
from the main flow and stored with their error descriptions for review;
they are never silently fixed or loaded into the database.

Validation testing: four deliberately invalid TEST records (id prefix
"TEST_", flag _is_test_record=True) are appended so we can prove the
schema catches each kind of error. They are always excluded from the
final dataset.

Run on its own:  python -m src.validator
"""
from collections import defaultdict

import numpy as np
import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaErrors

from src import config
from src.consumer import load_consumed_records
from src.stats import update_stats

ALLOWED_MAG_TYPES = ["mb", "ml", "md", "mw", "mww", "mwr", "mwb", "mwc", "mb_lg",
                     "ms", "ms_20", "ms_vx", "mh", "mi", "mlg", "mlv", "ml(texnet)"]
ALLOWED_STATUS = ["reviewed", "automatic"]
ALLOWED_ALERTS = ["green", "yellow", "orange", "red"]
WINDOW_START = pd.Timestamp(config.API_START_TIME, tz="UTC")
WINDOW_END = pd.Timestamp(config.API_END_TIME, tz="UTC")

# which rule a missing (null) value violates, per column
REQUIRED_RULE = {"id": "R1", "mag": "R2", "magType": "R3", "status": "R3", "tsunami": "R3",
                 "type": "R4", "latitude": "R5", "longitude": "R5", "depth": "R5", "sig": "R5",
                 "event_time": "R6", "updated_time": "R6", "net": "R1"}

NUMERIC_COLUMNS = ["mag", "longitude", "latitude", "depth", "felt", "cdi", "mmi",
                   "tsunami", "sig", "nst", "dmin", "rms", "gap"]


# ----------------------------------------------------------------- schema
EARTHQUAKE_SCHEMA = pa.DataFrameSchema(
    columns={
        # R1 identifier: required, non-empty, only letters/digits/underscore
        "id": pa.Column(str, nullable=False, checks=[
            pa.Check.str_length(min_value=4, error="R1 id must have >= 4 characters"),
            pa.Check.str_matches(r"^[A-Za-z0-9_]+$", error="R1 id has invalid characters"),
        ]),
        # R2 magnitude: required number in the physically possible range,
        #    and not below the requested API minimum
        "mag": pa.Column(float, nullable=False, checks=pa.Check.in_range(
            config.API_MIN_MAGNITUDE, 10.0, error="R2 magnitude outside [2.5, 10]")),
        # R3 allowed categorical values
        "magType": pa.Column(str, nullable=False, checks=pa.Check.isin(
            ALLOWED_MAG_TYPES, error="R3 unknown magnitude type")),
        "status": pa.Column(str, nullable=False, checks=pa.Check.isin(
            ALLOWED_STATUS, error="R3 status must be reviewed/automatic")),
        "alert": pa.Column(str, nullable=True, checks=pa.Check.isin(
            ALLOWED_ALERTS, error="R3 alert must be green/yellow/orange/red")),
        "tsunami": pa.Column(float, nullable=False, checks=pa.Check.isin(
            [0, 1], error="R3 tsunami flag must be 0 or 1")),
        # R4 only real earthquakes belong in this earthquake study
        "type": pa.Column(str, nullable=False, checks=pa.Check.eq(
            "earthquake", error="R4 event type is not 'earthquake'")),
        # R5 numeric boundaries for location and quality fields
        "latitude": pa.Column(float, nullable=False, checks=pa.Check.in_range(
            -90, 90, error="R5 latitude outside [-90, 90]")),
        "longitude": pa.Column(float, nullable=False, checks=pa.Check.in_range(
            -180, 180, error="R5 longitude outside [-180, 180]")),
        "depth": pa.Column(float, nullable=False, checks=pa.Check.in_range(
            -10, 800, error="R5 depth outside [-10, 800] km")),
        "sig": pa.Column(float, nullable=False, checks=pa.Check.ge(
            0, error="R5 significance must be >= 0")),
        "gap": pa.Column(float, nullable=True, checks=pa.Check.in_range(
            0, 360, error="R5 azimuthal gap outside [0, 360] degrees")),
        "rms": pa.Column(float, nullable=True, checks=pa.Check.ge(0, error="R5 rms must be >= 0")),
        # R6 date/time: required, inside the requested collection window
        "event_time": pa.Column(pd.DatetimeTZDtype(tz="UTC"), nullable=False, checks=[
            pa.Check.ge(WINDOW_START, error="R6 event_time before collection window"),
            pa.Check.lt(WINDOW_END, error="R6 event_time after collection window"),
        ]),
        "updated_time": pa.Column(pd.DatetimeTZDtype(tz="UTC"), nullable=False),
        "place": pa.Column(str, nullable=True),
        "net": pa.Column(str, nullable=False),
    },
    checks=[
        # R7 custom cross-field rule: a record cannot be updated before the event happened
        pa.Check(lambda df: df["updated_time"] >= df["event_time"],
                 element_wise=False, error="R7 updated_time earlier than event_time"),
    ],
    strict=False,   # extra columns (url, felt, ...) are allowed
)


# ----------------------------------------------------------------- helpers
def make_test_records(template: dict) -> list:
    """Four deliberately invalid records built from a real record."""
    base = {k: v for k, v in template.items() if not k.startswith("_")}
    base["_is_test_record"] = True
    return [
        {**base, "id": "TEST_001", "mag": 12.3, "latitude": 95.0},                    # R2 + R5
        {**base, "id": "TEST_002", "magType": "richter", "status": "pending",
         "tsunami": 2},                                                              # R3
        {**base, "id": "TEST_003", "depth": 950.0,
         "time": int(pd.Timestamp("2030-01-01", tz="UTC").timestamp() * 1000)},     # R5 + R6 + R7
        {**base, "id": "", "mag": None, "type": "quarry blast"},                     # R1 + R2 + R4
    ]


def prepare_frame(records: list) -> pd.DataFrame:
    """Minimal preparation so Pandera can check types (no cleaning yet)."""
    df = pd.DataFrame(records)
    if "_is_test_record" not in df:
        df["_is_test_record"] = False
    df["_is_test_record"] = df["_is_test_record"].fillna(False).astype(bool)
    for col in NUMERIC_COLUMNS:                    # unparsable -> NaN -> caught by not-null rules
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    df["event_time"] = pd.to_datetime(df["time"], unit="ms", utc=True, errors="coerce")
    df["updated_time"] = pd.to_datetime(df["updated"], unit="ms", utc=True, errors="coerce")
    for col in ["id", "magType", "status", "type", "net", "place", "alert"]:
        df[col] = df[col].astype(object).where(df[col].notna(), None)
    df["id"] = df["id"].fillna("")
    return df.reset_index(drop=True)


def collect_errors(exc: SchemaErrors) -> dict:
    """Row index -> list of human-readable rule violations."""
    errors = defaultdict(list)
    for _, case in exc.failure_cases.iterrows():
        idx = case["index"]
        if pd.isna(idx):
            continue
        rule = case["check"]
        if case.get("schema_context") == "DataFrameSchema":   # row-level (cross-field) check
            errors[int(idx)].append(f"{rule} [row-level check]")
            continue
        column = case["column"] if pd.notna(case["column"]) else "row"
        if rule == "not_nullable":
            rule = f"{REQUIRED_RULE.get(column, 'R0')} {column} is required (null / not a number)"
        errors[int(idx)].append(f"{rule} [{column}={case['failure_case']}]")
    return errors


def validate(df: pd.DataFrame):
    try:
        EARTHQUAKE_SCHEMA.validate(df, lazy=True)   # lazy = collect ALL errors
        errors = {}
    except SchemaErrors as exc:
        errors = collect_errors(exc)

    invalid_mask = df.index.isin(list(errors))
    invalid_df = df[invalid_mask].copy()
    invalid_df["validation_errors"] = [" | ".join(sorted(set(errors[i]))) for i in invalid_df.index]
    # test records never continue, even if they had passed
    valid_df = df[~invalid_mask & ~df["_is_test_record"]].copy()
    return valid_df, invalid_df


def run() -> pd.DataFrame:
    config.ensure_dirs()
    received = load_consumed_records()
    test_records = make_test_records(received[0])
    df = prepare_frame(received + test_records)
    print(f"[validator] {len(received)} received records + {len(test_records)} injected TEST records")

    valid_df, invalid_df = validate(df)
    real_invalid = invalid_df[~invalid_df["_is_test_record"]]
    test_invalid = invalid_df[invalid_df["_is_test_record"]]

    valid_df.to_csv(config.VALID_PATH, index=False)
    keep = ["id", "mag", "magType", "type", "status", "depth", "latitude", "event_time",
            "_is_test_record", "validation_errors"]
    invalid_df[keep].to_csv(config.INVALID_PATH, index=False)

    print(f"[validator] valid: {len(valid_df)} | invalid: {len(invalid_df)} "
          f"(real: {len(real_invalid)}, test: {len(test_invalid)}/{len(test_records)} detected)")
    for _, row in invalid_df.iterrows():
        label = "TEST" if row["_is_test_record"] else "REAL"
        print(f"   - [{label}] id='{row['id']}': {row['validation_errors']}")

    rule_counts = defaultdict(int)
    for text in invalid_df["validation_errors"]:
        for rule in {part.split()[0] for part in text.split(" | ")}:
            rule_counts[rule] += 1
    update_stats("validate", received=len(received), test_records_injected=len(test_records),
                 checked=len(df), valid=len(valid_df), invalid_total=len(invalid_df),
                 invalid_real=len(real_invalid), invalid_test=len(test_invalid),
                 real_invalid_ids=real_invalid["id"].tolist(),
                 violations_by_rule=dict(rule_counts))
    return valid_df


if __name__ == "__main__":
    run()
