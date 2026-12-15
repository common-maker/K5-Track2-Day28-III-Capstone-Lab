import json
import time

from confluent_kafka import Consumer, TopicPartition
from .engine import TOPICS, point_id_for


def read_batch(store):
    offsets = {topic: 0 for topic in TOPICS}
    for row in store.rows("bronze/cdc"):
        offsets[row["topic"]] = max(offsets[row["topic"]], row["offset_id"] + 1)
    consumer = Consumer({"bootstrap.servers": "kafka:9092", "group.id": "day28-bronze",
                         "enable.auto.commit": False, "auto.offset.reset": "earliest"})
    rows = []
    try:
        parts = [TopicPartition(topic, 0, offset) for topic, offset in offsets.items()]
        ends = {p.topic: consumer.get_watermark_offsets(p, timeout=8)[1] for p in parts}
        consumer.assign(parts)
        deadline = time.monotonic() + 20
        while any(offsets[k] < ends[k] for k in ends) and len(rows) < 10000:
            if time.monotonic() > deadline:
                raise TimeoutError("Kafka batch timed out")
            msg = consumer.poll(1)
            if msg is None:
                continue
            if msg.error():
                raise RuntimeError("Kafka poll failed")
            topic = msg.topic()
            offsets[topic] = msg.offset() + 1
            try:
                key = json.loads(msg.key())
                key_id = key.get("payload", key)["id"]
                body = json.loads(msg.value()) if msg.value() else None
                payload = body.get("payload", body) if body else None
                op = payload["op"] if payload else "tombstone"
                after = payload.get("after") if payload else None
                if not isinstance(key_id, str) or (op in ("c", "r", "u") and (not after or after["id"] != key_id)):
                    raise ValueError("Mismatched key")
                rows.append(dict(topic=topic, partition=msg.partition(), offset_id=msg.offset(),
                                 key_id=key_id, op="c" if op == "r" else op,
                                 after_json=json.dumps(after) if after else None,
                                 source_ms=(payload or {}).get("ts_ms") or msg.timestamp()[1]))
            except (KeyError, ValueError, TypeError, AttributeError):
                store.put("quarantine/" + point_id_for(f"{topic}-{msg.offset()}") + ".json",
                          {"invalid_envelope": True, "topic": topic, "offset": msg.offset()})
    finally:
        consumer.close()
    return rows
