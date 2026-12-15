import json
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx
from .common import compose_exec, host_url, load_env, sql


def wait_for(condition, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if condition():
            return True
        time.sleep(2)
    return False


def new_account():
    key = f"C-{uuid4().int % 10**12 + 10**12}"
    sql(f"INSERT INTO crm.accounts VALUES ('{key}','CP probe','Tây Nguyên','sme','active',1000000,now())")
    return key


def checkpoint_snapshot():
    # Run the broker read inside the pipeline network. Return counts, never customer data.
    script = """
import json
from services.pipeline.cdc import read_batch
from services.pipeline.engine import TOPICS
class Empty:
    def rows(self, name): return []
    def put(self, key, value): raise ValueError("Invalid event")
rows = read_batch(Empty())
state = {t: set() for t in TOPICS}
for r in rows:
    keys = state[r['topic']]
    if r['op'] in ('d','tombstone'):
        keys.discard(r['key_id'])
    else:
        keys.add(r['key_id'])
print(json.dumps({TOPICS[t]:len(keys) for t,keys in state.items()}))
"""
    return json.loads(compose_exec("pipeline", "python", "-c", script))


def check():
    if not Path("data_gen/Dockerfile").exists():
        return ["C1 data_gen is missing"]
    from data_gen.generate import write_dataset_files
    seed = int(load_env().get("SEED", 28))
    with tempfile.TemporaryDirectory() as folder:
        checksum = write_dataset_files(seed, Path(folder) / "a")
        if checksum != write_dataset_files(seed, Path(folder) / "b"):
            return ["dataset not deterministic"]
        print("seed", seed, "checksum", checksum)
    status = httpx.get(host_url("connect") + "/connectors/vin-postgres-cdc/status").raise_for_status().json()
    if (status["connector"]["state"] != "RUNNING" or not status["tasks"]
            or any(t["state"] != "RUNNING" for t in status["tasks"])):
        return ["connector or task not running"]
    counts = checkpoint_snapshot()
    for table in ("crm.accounts", "erp.orders", "erp.credit_requests"):
        n = int(sql(f"SELECT count(*) FROM {table}"))
        print(table, "source", n, "topic", counts[table.split(".")[1]])
        if not n or n != counts[table.split(".")[1]]:
            return ["CDC count mismatch: " + table]
    key = new_account()
    try:
        script = """
import time, json, sys
from confluent_kafka import Consumer, TopicPartition
c = Consumer({'bootstrap.servers':'kafka:9092','group.id':'cp2','enable.auto.commit':False})
p = TopicPartition('vin.crm.accounts', 0)
low, end = c.get_watermark_offsets(p, timeout=4)
c.assign([TopicPartition(p.topic,0,max(low,end-50))])
until = time.monotonic()+8
while time.monotonic()<until:
    m = c.poll(0.3)
    if m and not m.error() and m.value():
        obj = json.loads(m.value())
        obj = obj.get('payload',obj)
        after = obj.get('after') or {}
        if obj.get('op')=='u' and after.get('id')==sys.argv[1] and after['credit_vnd']==2000000:
            print('ok')
            break
c.close()
"""
        start = time.monotonic()
        sql(f"UPDATE crm.accounts SET credit_vnd=2000000,updated_at=now() WHERE id='{key}'")
        result = compose_exec("pipeline", "python", "-c", script, key)
        elapsed = time.monotonic() - start
        print("CDC update seconds", round(elapsed, 2))
        if result != "ok" or elapsed > 10:
            return ["CDC update not seen within 10s"]
    finally:
        sql(f"DELETE FROM crm.accounts WHERE id='{key}'")
    return []
