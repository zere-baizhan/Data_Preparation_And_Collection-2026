"""
Stage 1 - Data collection from the USGS Earthquake Catalog API.

Endpoint : https://earthquake.usgs.gov/fdsnws/event/1/query
Params   : format=geojson, starttime, endtime, minmagnitude,
           orderby=time-asc, limit (page size), offset (1-based paging)

The raw GeoJSON features are saved unchanged to data/raw_api_response.json
and a flattened copy (same values, one row per event) to data/raw_data.csv.

Run on its own:  python -m src.api_client
"""
import json
import sys
import time

import pandas as pd
import requests

from src import config
from src.stats import update_stats


class APICollectionError(RuntimeError):
    """Raised when the API cannot deliver usable data."""


def _get_with_retries(params: dict) -> dict:
    """GET one page; retry on network errors, timeouts and 5xx/429 answers."""
    last_error = None
    for attempt in range(1, config.API_MAX_RETRIES + 1):
        try:
            response = requests.get(config.API_URL, params=params, timeout=config.API_TIMEOUT_SEC)
            if response.status_code == 200:
                return response.json()
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = f"HTTP {response.status_code} (temporary)"
            else:
                # 400 = bad parameters, 404 = wrong URL ... retrying will not help
                raise APICollectionError(
                    f"API returned HTTP {response.status_code}: {response.text[:200]}"
                )
        except requests.exceptions.Timeout:
            last_error = "request timed out"
        except requests.exceptions.ConnectionError as exc:
            last_error = f"connection error: {exc}"
        except ValueError as exc:  # invalid JSON body
            last_error = f"invalid JSON in response: {exc}"
        wait = 2 ** attempt
        print(f"  [api] attempt {attempt}/{config.API_MAX_RETRIES} failed ({last_error}); retrying in {wait}s")
        time.sleep(wait)
    raise APICollectionError(f"giving up after {config.API_MAX_RETRIES} attempts: {last_error}")


def count_available() -> int:
    """Ask the API how many events match (the /count endpoint)."""
    params = {
        "format": "geojson",
        "starttime": config.API_START_TIME,
        "endtime": config.API_END_TIME,
        "minmagnitude": config.API_MIN_MAGNITUDE,
    }
    url = config.API_URL.replace("/query", "/count")
    response = requests.get(url, params=params, timeout=config.API_TIMEOUT_SEC)
    response.raise_for_status()
    return int(response.json()["count"])


def fetch_features() -> list:
    """Download all matching GeoJSON features page by page."""
    features, offset = [], 1
    while True:
        params = {
            "format": "geojson",
            "starttime": config.API_START_TIME,
            "endtime": config.API_END_TIME,
            "minmagnitude": config.API_MIN_MAGNITUDE,
            "orderby": "time-asc",
            "limit": config.API_PAGE_SIZE,
            "offset": offset,
        }
        payload = _get_with_retries(params)
        if payload.get("type") != "FeatureCollection" or "features" not in payload:
            raise APICollectionError("unexpected response structure (no 'features' list)")
        page = payload["features"]
        print(f"  [api] page offset={offset:<5} -> {len(page)} events")
        features.extend(page)
        if len(page) < config.API_PAGE_SIZE:
            break
        offset += config.API_PAGE_SIZE
    return features


def flatten_feature(feature: dict) -> dict:
    """Turn one GeoJSON feature into a flat record (values are not modified)."""
    props = feature.get("properties", {}) or {}
    coords = (feature.get("geometry") or {}).get("coordinates") or [None, None, None]
    coords = list(coords) + [None] * (3 - len(coords))
    return {
        "id": feature.get("id"),
        "mag": props.get("mag"),
        "magType": props.get("magType"),
        "place": props.get("place"),
        "time": props.get("time"),          # epoch milliseconds (UTC)
        "updated": props.get("updated"),    # epoch milliseconds (UTC)
        "longitude": coords[0],
        "latitude": coords[1],
        "depth": coords[2],                 # km
        "felt": props.get("felt"),
        "cdi": props.get("cdi"),
        "mmi": props.get("mmi"),
        "alert": props.get("alert"),
        "status": props.get("status"),
        "tsunami": props.get("tsunami"),
        "sig": props.get("sig"),
        "net": props.get("net"),
        "nst": props.get("nst"),
        "dmin": props.get("dmin"),
        "rms": props.get("rms"),
        "gap": props.get("gap"),
        "type": props.get("type"),
        "url": props.get("url"),
    }


def collect() -> list:
    """Collect, preserve raw copies and return the flat records."""
    config.ensure_dirs()
    print(f"[api] USGS query {config.API_START_TIME} .. {config.API_END_TIME}, M >= {config.API_MIN_MAGNITUDE}")
    try:
        print(f"[api] API reports {count_available()} matching events")
    except requests.exceptions.RequestException as exc:
        print(f"[api] /count endpoint unavailable ({exc}); continuing with /query")

    features = fetch_features()
    if len(features) < config.MIN_REQUIRED_RECORDS:
        raise APICollectionError(
            f"only {len(features)} records collected, at least {config.MIN_REQUIRED_RECORDS} required"
        )

    config.RAW_JSON_PATH.write_text(json.dumps(features))
    records = [flatten_feature(f) for f in features]
    pd.DataFrame(records).to_csv(config.RAW_CSV_PATH, index=False)

    update_stats("collect", records=len(records),
                 window=f"{config.API_START_TIME}..{config.API_END_TIME}",
                 min_magnitude=config.API_MIN_MAGNITUDE)
    print(f"[api] collected {len(records)} records -> {config.RAW_CSV_PATH.name}, {config.RAW_JSON_PATH.name}")
    return records


def load_raw_records() -> list:
    """Read the preserved raw records (used by the producer)."""
    if not config.RAW_JSON_PATH.exists():
        raise FileNotFoundError(f"{config.RAW_JSON_PATH} not found - run `python -m src.api_client` first")
    return [flatten_feature(f) for f in json.loads(config.RAW_JSON_PATH.read_text())]


if __name__ == "__main__":
    try:
        collect()
    except APICollectionError as exc:
        print(f"[api] ERROR: {exc}")
        sys.exit(1)
