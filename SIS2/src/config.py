"""
Central configuration for the SIS2 earthquake pipeline.

Every value can be overridden with an environment variable, so nothing
personal or machine-specific is hard-coded. See `.env.example`.
"""
import os
from pathlib import Path

# ---------------------------------------------------------------- paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
FIGURES_DIR = PROJECT_ROOT / "figures"
SQL_DIR = PROJECT_ROOT / "sql"

RAW_JSON_PATH = DATA_DIR / "raw_api_response.json"      # untouched API features
RAW_CSV_PATH = DATA_DIR / "raw_data.csv"                 # flattened, unmodified values
CONSUMED_PATH = DATA_DIR / "consumed_messages.jsonl"     # what the consumer received
VALID_PATH = DATA_DIR / "validated_records.csv"          # passed Pandera
INVALID_PATH = DATA_DIR / "invalid_records.csv"          # quarantined + error reasons
PROCESSED_PATH = DATA_DIR / "processed_earthquakes.csv"  # cleaned + transformed
DB_PATH = Path(os.getenv("SQLITE_DB_PATH", DATA_DIR / "output.db"))
STATS_PATH = DATA_DIR / "pipeline_stats.json"            # counts from every stage

# ---------------------------------------------------------------- API
# USGS Earthquake Catalog (FDSN Event Web Service) - public, no key needed.
API_URL = os.getenv("USGS_API_URL", "https://earthquake.usgs.gov/fdsnws/event/1/query")
# A fixed, closed time window keeps the run reproducible.
API_START_TIME = os.getenv("USGS_START_TIME", "2026-10-01")
API_END_TIME = os.getenv("USGS_END_TIME", "2026-11-01")
API_MIN_MAGNITUDE = float(os.getenv("USGS_MIN_MAGNITUDE", "2.5"))
API_PAGE_SIZE = int(os.getenv("USGS_PAGE_SIZE", "500"))   # records per request
API_TIMEOUT_SEC = int(os.getenv("USGS_TIMEOUT_SEC", "30"))
API_MAX_RETRIES = int(os.getenv("USGS_MAX_RETRIES", "3"))
MIN_REQUIRED_RECORDS = 200

# ---------------------------------------------------------------- Kafka
KAFKA_BOOTSTRAP_SERVERS = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "usgs_earthquakes")
KAFKA_PARTITIONS = int(os.getenv("KAFKA_PARTITIONS", "3"))
KAFKA_REPLICATION = int(os.getenv("KAFKA_REPLICATION", "1"))
KAFKA_CONSUMER_GROUP = os.getenv("KAFKA_CONSUMER_GROUP", "sis2-earthquake-consumer")
# Consumer stops when it has seen END_OF_STREAM on every partition, or after
# this many ms without any new message (safety net so it never hangs).
KAFKA_CONSUMER_IDLE_TIMEOUT_MS = int(os.getenv("KAFKA_CONSUMER_IDLE_TIMEOUT_MS", "15000"))
END_OF_STREAM = "END_OF_STREAM"


def ensure_dirs() -> None:
    for folder in (DATA_DIR, FIGURES_DIR):
        folder.mkdir(parents=True, exist_ok=True)
