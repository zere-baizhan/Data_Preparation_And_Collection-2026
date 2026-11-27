"""
Stage 2b - Kafka Consumer.

Subscribes to the topic as part of a consumer group, deserializes every
JSON message back into a dict and writes the received records to
data/consumed_messages.jsonl.

Termination condition (finite stream):
  * stop when an END_OF_STREAM control message has been received from
    every partition of the topic, OR
  * stop after KAFKA_CONSUMER_IDLE_TIMEOUT_MS without new messages
    (safety net, e.g. if the producer crashed before sending the markers).

Offsets are committed, so a second run of the consumer only reads
messages produced after the previous run.

Run on its own:  python -m src.consumer
"""
import json
import sys

from kafka import KafkaConsumer
from kafka.errors import KafkaConnectionError, KafkaError, KafkaTimeoutError

from src import config
from src.stats import update_stats


def deserialize(raw: bytes):
    """UTF-8 bytes -> JSON text -> Python dict. Returns None if broken."""
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def build_consumer() -> KafkaConsumer:
    return KafkaConsumer(
        config.KAFKA_TOPIC,
        bootstrap_servers=config.KAFKA_BOOTSTRAP_SERVERS,
        group_id=config.KAFKA_CONSUMER_GROUP,
        client_id="sis2-consumer",
        auto_offset_reset="earliest",    # first run starts at the beginning
        enable_auto_commit=False,         # we commit after writing to disk
        value_deserializer=lambda b: b,   # deserialize ourselves to catch errors
        consumer_timeout_ms=config.KAFKA_CONSUMER_IDLE_TIMEOUT_MS,
    )


def consume() -> dict:
    consumer = build_consumer()
    records, malformed = [], 0
    finished_partitions = set()
    stop_reason = "idle timeout"

    # Read topic metadata (NOT poll - poll would fetch and lose messages)
    # so we know how many END_OF_STREAM markers to expect.
    if config.KAFKA_TOPIC not in consumer.topics():
        print(f"[consumer] WARNING: topic '{config.KAFKA_TOPIC}' does not exist yet - run the producer first")
    all_partitions = consumer.partitions_for_topic(config.KAFKA_TOPIC) or set()
    print(f"[consumer] subscribed to '{config.KAFKA_TOPIC}' (partitions: {sorted(all_partitions)})")

    # write to a temporary file first; it replaces the previous output only
    # if this run actually received messages
    tmp_path = config.CONSUMED_PATH.with_suffix(".jsonl.tmp")
    with open(tmp_path, "w", encoding="utf-8") as out:
        try:
            for message in consumer:
                value = deserialize(message.value)
                if value is None:
                    malformed += 1
                    print(f"[consumer] skipped malformed message at p{message.partition} offset {message.offset}")
                    continue
                if value.get("_control") == config.END_OF_STREAM:
                    finished_partitions.add(message.partition)
                    if all_partitions and finished_partitions >= all_partitions:
                        stop_reason = "END_OF_STREAM received on all partitions"
                        break
                    continue
                value["_partition"] = message.partition
                value["_offset"] = message.offset
                records.append(value)
                out.write(json.dumps(value, ensure_ascii=False) + "\n")
                if len(records) % 250 == 0:
                    print(f"[consumer] ... {len(records)} messages consumed")
        except KafkaError as exc:
            stop_reason = f"Kafka error: {exc}"
            print(f"[consumer] ERROR while consuming: {exc}")
        finally:
            try:
                consumer.commit()
            except KafkaError as exc:
                print(f"[consumer] could not commit offsets: {exc}")
            consumer.close()

    run_ids = sorted({r.get("_run_id") for r in records})
    print(f"[consumer] consumed OK: {len(records)} | malformed: {malformed} | stop: {stop_reason}")
    if not records:
        tmp_path.unlink(missing_ok=True)
        print("[consumer] no new messages (offsets already committed) - previous output kept")
        return {"consumed": 0, "malformed": malformed, "stop_reason": stop_reason}
    tmp_path.replace(config.CONSUMED_PATH)
    update_stats("consume", topic=config.KAFKA_TOPIC, consumed=len(records), malformed=malformed,
                 stop_reason=stop_reason, run_ids=run_ids)
    return {"consumed": len(records), "malformed": malformed, "stop_reason": stop_reason}


def load_consumed_records() -> list:
    if not config.CONSUMED_PATH.exists():
        raise FileNotFoundError(f"{config.CONSUMED_PATH} not found - run the consumer first")
    with open(config.CONSUMED_PATH, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


if __name__ == "__main__":
    try:
        consume()
    except (KafkaConnectionError, KafkaTimeoutError):
        print(f"[consumer] ERROR: no Kafka broker at {config.KAFKA_BOOTSTRAP_SERVERS}. "
              "Start Kafka first (see README).")
        sys.exit(1)
