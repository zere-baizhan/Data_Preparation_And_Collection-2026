"""
SIS2 - Earthquake data streaming & validation pipeline (orchestrator).

    USGS API -> raw files -> Kafka producer -> topic -> Kafka consumer
             -> Pandera validation -> pandas/NumPy cleaning -> SQLite -> EDA -> verification

Usage
    python main.py                 # full pipeline (fresh database, load executed twice)
    python main.py --keep-db       # keep existing output.db (upsert into it)
    python main.py --stage load    # run a single stage
"""
import argparse
import socket
import sys
import time
import warnings

warnings.filterwarnings("ignore", message=".*OpenSSL.*")

from src import config  # noqa: E402


def broker_reachable() -> bool:
    host, port = config.KAFKA_BOOTSTRAP_SERVERS.split(",")[0].split(":")
    try:
        with socket.create_connection((host, int(port)), timeout=3):
            return True
    except OSError:
        return False


STAGE_TIMES = {}
_current = {"name": None, "start": None}


def banner(title: str) -> None:
    """Print a stage header and time the previous stage."""
    _close_stage()
    _current.update(name=title, start=time.time())
    print("\n" + "=" * 70 + f"\n  {title}\n" + "=" * 70)


def _close_stage() -> None:
    if _current["name"]:
        STAGE_TIMES[_current["name"]] = time.time() - _current["start"]
        _current["name"] = None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", choices=["all", "collect", "produce", "consume", "validate",
                                            "clean", "load", "analyze", "verify"], default="all")
    parser.add_argument("--keep-db", action="store_true", help="do not recreate output.db")
    args = parser.parse_args()
    config.ensure_dirs()
    run_all = args.stage == "all"
    started = time.time()

    from src import analysis, api_client, cleaner, consumer, loader, producer, validator, verify

    try:
        if run_all or args.stage in ("produce", "consume"):
            if not broker_reachable():
                print(f"ERROR: Kafka broker not reachable at {config.KAFKA_BOOTSTRAP_SERVERS}. "
                      "Start it first (README, step 3).")
                return 1
        if run_all or args.stage == "collect":
            banner("STAGE 1  API data collection (USGS)")
            api_client.collect()
        if run_all or args.stage == "produce":
            banner("STAGE 2a Kafka producer")
            producer.run()
        if run_all or args.stage == "consume":
            banner("STAGE 2b Kafka consumer")
            consumer.consume()
        if run_all or args.stage == "validate":
            banner("STAGE 3  Pandera validation")
            validator.run()
        if run_all or args.stage == "clean":
            banner("STAGE 4  Cleaning & transformation")
            cleaner.run()
        if run_all or args.stage == "load":
            banner("STAGE 5  SQLite load (executed twice = idempotency test)")
            if run_all and not args.keep_db and config.DB_PATH.exists():
                config.DB_PATH.unlink()
                print(f"[main] removed old {config.DB_PATH.name} for a clean run")
            loader.run(times=2)
        if run_all or args.stage == "analyze":
            banner("STAGE 6  Exploratory data analysis")
            analysis.run()
        if run_all or args.stage == "verify":
            banner("STAGE 7  Pipeline verification")
            ok = verify.run()
            if not ok:
                _close_stage()
                return 2
    except (api_client.APICollectionError, FileNotFoundError, RuntimeError) as exc:
        print(f"\nPIPELINE STOPPED: {exc}")
        return 1

    _close_stage()
    print("\n[main] stage durations:")
    for name, seconds in STAGE_TIMES.items():
        print(f"   {seconds:7.1f}s  {name}")
    print(f"[main] finished in {time.time() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
