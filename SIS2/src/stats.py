"""Small helper that records the record count of every pipeline stage."""
import json
from datetime import datetime, timezone

from src.config import STATS_PATH, ensure_dirs


def load_stats() -> dict:
    if STATS_PATH.exists():
        return json.loads(STATS_PATH.read_text())
    return {}


def update_stats(stage: str, **values) -> dict:
    ensure_dirs()
    stats = load_stats()
    stats[stage] = {**values, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    STATS_PATH.write_text(json.dumps(stats, indent=2, default=str))
    return stats
