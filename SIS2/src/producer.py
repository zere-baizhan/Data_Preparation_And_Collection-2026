"""
Stage 2a - Kafka Producer.

Reads the preserved raw API records, makes sure the topic exists, and
publishes every record as a JSON message (key = USGS event id, so the
same event always lands on the same partition). After the data, one
END_OF_STREAM control message is sent to *every* partition so the
consumer knows when the finite stream is finished.

Run on its own:  python -m src.producer
"""
import json
import sys
import uuid
from datetime import datetime, timezone

from kafka import KafkaProducer
from kafka.admin import KafkaAdminClient, NewTopic
from kafka.errors import KafkaConnectionError, KafkaError, KafkaTimeoutError, TopicAlreadyExistsError

from src import config
from src.api_client import load_raw_records
from src.stats import update_stats


def serialize(value: dict) -> bytes:
    """Python dict -> JSON text -> UTF-8 bytes (what Kafka stores)."""
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def ensure_topic() -> None:
    """Create the topic if it does not exist yet."""
    admin = KafkaAdminClient(bootstrap_servers=config.KAFKA_BOOTSTRAP_SERVERS,
                             client_id="sis2-admin")
    try:
        topic = NewTopic(name=config.KAFKA_TOPIC,
                         num_partitions=config.KAFKA_PARTITIONS,
                         replication_factor=config.KAFKA_REPLICATION,
                         topic_configs={"retention.ms": str(7 * 24 * 3600 * 1000)})
        admin.create_topics([topic])
        print(f"[producer] created topic '{config.KAFKA_TOPIC}' "
              f"({config.KAFKA_PARTITIONS} partitions, RF={config.KAFKA_REPLICATION})")
    except TopicAlreadyExistsError:
        print(f"[producer] topic '{config.KAFKA_TOPIC}' already exists")
    finally:
        admin.close()


def build_producer() -> KafkaProducer:
    return KafkaProducer(
        bootstrap_servers=config.KAFKA_BOOTSTRAP_SERVERS,
        client_id="sis2-producer",
        key_serializer=lambda k: k.encode("utf-8"),
        value_serializer=serialize,
        acks="all",          # wait until the broker has stored the message
        retries=5,           # retry transient send failures
        linger_ms=10,
    )


def publish(records: list) -> dict:
    run_id = uuid.uuid4().hex[:8]
    producer = build_producer()
    partitions = sorted(producer.partitions_for(config.KAFKA_TOPIC) or [])
    published, failed = 0, 0
    per_partition = {p: 0 for p in partitions}

    print(f"[producer] run {run_id}: sending {len(records)} records to '{config.KAFKA_TOPIC}'")
    futures = []
    for record in records:
        message = {**record, "_run_id": run_id,
                   "_produced_at": datetime.now(timezone.utc).isoformat()}
        try:
            futures.append(producer.send(config.KAFKA_TOPIC, key=str(record["id"]), value=message))
        except (KafkaError, TypeError, ValueError) as exc:
            failed += 1
            print(f"[producer] could not queue record {record.get('id')}: {exc}")

    # Wait for the broker acknowledgement of every message.
    for future in futures:
        try:
            metadata = future.get(timeout=30)
            published += 1
            per_partition[metadata.partition] = per_partition.get(metadata.partition, 0) + 1
        except KafkaError as exc:
            failed += 1
            print(f"[producer] delivery failed: {exc}")

    # Finite stream: tell the consumer, on every partition, that we are done.
    for partition in partitions:
        control = {"_control": config.END_OF_STREAM, "_run_id": run_id, "expected_total": published}
        producer.send(config.KAFKA_TOPIC, key=config.END_OF_STREAM, value=control,
                      partition=partition).get(timeout=30)
    producer.flush()
    producer.close()

    print(f"[producer] published OK: {published} | failed: {failed} | per partition: {per_partition}")
    update_stats("produce", topic=config.KAFKA_TOPIC, run_id=run_id, attempted=len(records),
                 published=published, failed=failed,
                 per_partition={str(k): v for k, v in per_partition.items()})
    return {"run_id": run_id, "published": published, "failed": failed}


def run() -> dict:
    records = load_raw_records()
    ensure_topic()
    return publish(records)


if __name__ == "__main__":
    try:
        run()
    except (KafkaConnectionError, KafkaTimeoutError):
        print(f"[producer] ERROR: no Kafka broker at {config.KAFKA_BOOTSTRAP_SERVERS}. "
              "Start Kafka first (see README).")
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[producer] ERROR: {exc}")
        sys.exit(1)
