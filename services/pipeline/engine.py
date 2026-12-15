import hashlib
import inspect
import json
import re
import time
from datetime import datetime, timezone
from functools import wraps
from uuid import NAMESPACE_URL, uuid5

import duckdb
import pyarrow as pa
import yaml
from qdrant_client import models

from services.common import metrics
from services.common.schemas import ACCOUNT_FACT_KEYS
from .storage import Storage

FIELDS = {
    "accounts": "id display_name region segment status credit_vnd updated_at",
    "orders": "id account_id amount_vnd status updated_at",
    "credit_requests": "id account_id requested_vnd reason status idempotency_key updated_at",
    "documents": "id title category min_role content",
}
TOPICS = {"vin.crm.accounts": "accounts", "vin.erp.orders": "orders",
          "vin.erp.credit_requests": "credit_requests"}
BRONZE = pa.schema([(k, pa.int64() if k in ("partition", "offset_id", "source_ms") else pa.string())
                    for k in "topic partition offset_id key_id op after_json source_ms".split()])


def point_id_for(doc_id):
    return str(uuid5(NAMESPACE_URL, "vin-day28/" + doc_id))


class ContractViolationError(Exception):
    def __init__(self, failed):
        super().__init__("Contract violation")
        self.failed = failed


def step(name):
    def decorate(fn):
        @wraps(fn)
        def run(self, *args, **kwargs):
            bound = inspect.signature(fn).bind(self, *args, **kwargs).arguments
            run_id = bound["run_id"]
            scope = bound.get("scope")
            task = "docs_contract" if name == "contract" and scope == "documents" else name
            uid = str(uuid5(NAMESPACE_URL, run_id + "/" + task))

            def emit(state, rows):
                now = datetime.now(timezone.utc)
                self.store.put(f"lineage/{now:%Y%m%d}/{uid}-{state}.json", {
                    "eventType": state, "eventTime": now.isoformat(), "run": {"runId": uid},
                    "job": {"namespace": "vin-day28", "name": task}, "inputs": [],
                    "outputs": [{"namespace": "lake", "name": task,
                                 "facets": {"outputStatistics": {"rowCount": rows}}}],
                    "producer": "https://vin-day28/pipeline", "rowCount": rows})
            emit("START", 0)
            try:
                result = fn(self, *args, **kwargs)
            except Exception:
                metrics.day28_pipeline_steps_total.labels(task, "error").inc()
                emit("FAIL", 0)
                raise
            emit("COMPLETE", result.get("rows", result.get("upserted", 0)))
            metrics.day28_pipeline_steps_total.labels(task, "ok").inc()
            return result
        return run
    return decorate


def typed_rows(name, rows):
    schema = pa.schema([(k, pa.int64() if k.endswith("_vnd") else pa.string())
                        for k in FIELDS[name].split()])
    return pa.Table.from_pylist(rows, schema=schema)


class LakehouseEngine:
    def __init__(self, storage_root, contracts_dir, storage_options=None):
        self.store = Storage(storage_root, storage_options)
        self.contracts = contracts_dir

    @step("bronze")
    def append_bronze_events(self, events, run_id):
        if callable(events):
            events = events(self.store)
        known = {(r["topic"], r["partition"], r["offset_id"]) for r in self.store.rows("bronze/cdc")}
        fresh = []
        for row in events:
            key = row["topic"], row["partition"], row["offset_id"]
            if key in known:
                continue
            if (row["topic"] not in TOPICS or row["op"] not in ("c", "u", "r", "d", "tombstone")
                    or not isinstance(row.get("key_id"), str)
                    or not re.fullmatch(r"[A-Z]-\d+", row["key_id"])):
                self.store.put(f"quarantine/{point_id_for(str(key))}.json", {"invalid": key})
                continue
            known.add(key)
            fresh.append(row)
        if fresh:
            self.store.write("bronze/cdc", pa.Table.from_pylist(fresh, schema=BRONZE), append=True)
        return {"changed": bool(fresh), "rows": len(fresh)}

    def needs_publish(self):
        bronze = self.store.table("bronze/cdc")
        latest = self.store.get("manifests/latest.json") or {}
        return bronze is not None and latest.get("bronze_version") != bronze.version()

    @step("silver")
    def build_silver(self, run_id, scope="lakehouse"):
        snapshot = self.store.table("bronze/cdc")
        bronze = snapshot.to_pyarrow_table(engine="datafusion")
        count = 0
        with duckdb.connect() as db:
            db.register("cdc", bronze)
            for topic, name in TOPICS.items():
                rows = db.execute("""
                    SELECT after_json FROM (
                      SELECT *, row_number() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                      FROM cdc WHERE topic = ? AND op <> 'tombstone'
                    ) WHERE rn = 1 AND op <> 'd'""", [topic]).fetchall()
                data = [json.loads(value) for value, in rows]
                self.store.write("silver/" + name, typed_rows(name, data))
                count += len(data)
        self.store.put("manifests/silver-source.json", {"bronze_version": snapshot.version()})
        return {"rows": count}

    def register_silver(self, db, scope):
        names = ["documents"] if scope == "documents" else TOPICS.values()
        versions = {}
        for name in names:
            table = self.store.table("silver/" + name)
            db.register(name, table.to_pyarrow_table(engine="datafusion"))
            versions[name] = table.version()
        return versions

    @step("contract")
    def check_contracts(self, run_id, scope="lakehouse"):
        if scope not in ("lakehouse", "documents"):
            raise ValueError("Unknown scope")
        rules = yaml.safe_load((self.contracts / (scope + ".yaml")).read_text(encoding="utf8"))["checks"]
        with duckdb.connect() as db:
            versions = self.register_silver(db, scope)
            failed = [{"check": name, "violations": n} for name, query in rules.items()
                      if (n := db.execute(query).fetchone()[0])]
        report = dict(ok=not failed, checks=len(rules), failed=failed, versions=versions)
        key = point_id_for(run_id + "/" + scope) + ".json"
        self.store.put("contracts/" + key, report)
        if failed:
            self.store.put("quarantine/" + key, report)
            raise ContractViolationError(failed)
        self.store.put("contracts/" + scope + "-passed.json", versions)
        return report

    @step("gold")
    def build_gold(self, run_id):
        with duckdb.connect() as db:
            versions = self.register_silver(db, "lakehouse")
            if versions != self.store.get("contracts/lakehouse-passed.json"):
                raise ContractViolationError([{"check": "unverified_silver"}])
            facts = db.sql("""
                WITH sales AS (
                  SELECT account_id, count(*) n, sum(amount_vnd)::BIGINT total FROM orders
                  WHERE status IN ('confirmed','paid') GROUP BY account_id
                ), requests AS (
                  SELECT account_id, count(*) n FROM credit_requests WHERE status='submitted' GROUP BY account_id
                )
                SELECT a.id AS account_id, a.display_name, a.region, a.segment, a.status, a.credit_vnd,
                       coalesce(s.n,0) AS confirmed_orders_count, coalesce(s.total,0) AS confirmed_total_vnd,
                       coalesce(r.n,0) AS open_credit_requests_count, a.updated_at
                FROM accounts a LEFT JOIN sales s ON s.account_id=a.id
                LEFT JOIN requests r ON r.account_id=a.id ORDER BY a.id
            """).to_arrow_table()
            db.register("facts", facts)
            summary = db.sql("""
                SELECT region, count(*) AS accounts_count, sum(confirmed_total_vnd)::BIGINT AS confirmed_total_vnd,
                sum(confirmed_orders_count)::BIGINT AS confirmed_orders_count FROM facts GROUP BY region
            """).to_arrow_table()
        candidate = self.store.get("manifests/candidate.json")
        if not candidate or candidate["silver"] != versions:
            candidate = {**self.store.get("manifests/silver-source.json"),
                         "gold_version": self.store.write("gold/account_facts", facts),
                         "region_version": self.store.write("gold/region_summary", summary), "silver": versions}
            self.store.put("manifests/candidate.json", candidate)
        return {"gold_version": candidate["gold_version"], "rows": len(facts)}

    def facts(self, version):
        for row in self.store.rows("gold/account_facts", version):
            row["gold_version"] = version
            yield {k: row[k] for k in ACCOUNT_FACT_KEYS}

    @step("publish")
    def publish(self, run_id, dsn=None):
        manifest = self.store.get("manifests/candidate.json")
        versions = {n: self.store.table("silver/" + n).version() for n in TOPICS.values()}
        if not manifest or manifest["silver"] != versions:
            raise ContractViolationError([{"check": "stale_gold"}])
        v = manifest["gold_version"]
        rows = list(self.facts(v))
        if dsn:
            import psycopg
            columns = ",".join(ACCOUNT_FACT_KEYS)
            update = ",".join(f"{k}=excluded.{k}" for k in ACCOUNT_FACT_KEYS[1:])
            with psycopg.connect(dsn) as conn, conn.cursor() as cursor:
                cursor.executemany(f"INSERT INTO serving.account_features ({columns}) VALUES "
                                   f"({','.join(['%s'] * len(ACCOUNT_FACT_KEYS))}) "
                                   f"ON CONFLICT(account_id) DO UPDATE SET {update}",
                                   [tuple(r.values()) for r in rows])
                cursor.execute("DELETE FROM serving.account_features WHERE gold_version <> %s", (v,))
        now = time.time()
        last = max(r["source_ms"] for r in self.store.rows("bronze/cdc"))
        delay = max(0, now - last / 1000)
        manifest.update(published_at=datetime.now(timezone.utc).isoformat(), cdc_delay_seconds=delay)
        self.store.put("manifests/latest.json", manifest)
        metrics.day28_pipeline_gold_version.set(v)
        metrics.day28_pipeline_published_seconds.set(now)
        metrics.day28_pipeline_cdc_delay_seconds.set(delay)
        return {**manifest, "rows": len(rows)}

    def get_account_fact(self, account_id):
        manifest = self.store.get("manifests/latest.json")
        if manifest:
            return next((r for r in self.facts(manifest["gold_version"]) if r["account_id"] == account_id), None)

    @step("docs_bronze")
    def docs_bronze(self, run_id, docs_dir):
        docs = [json.loads(p.read_text(encoding="utf8")) for p in sorted(docs_dir.glob("*.json"))]
        snapshot = {d["id"]: hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest() for d in docs}
        if len(snapshot) != len(docs):
            raise ContractViolationError([{"check": "duplicate_id"}])
        old = self.store.get("manifests/docs.json")
        if snapshot == old:
            return {"changed": False, "rows": 0}
        existing = {d["revision"] for d in self.store.rows("bronze/documents")}
        fresh = [dict(revision=snapshot[d["id"]], body=json.dumps(d)) for d in docs
                 if snapshot[d["id"]] not in existing]
        if fresh:
            self.store.write("bronze/documents", pa.Table.from_pylist(fresh), append=True)
        self.store.put("manifests/docs.json", snapshot)
        return {"changed": True, "rows": len(fresh)}

    @step("docs_silver")
    def docs_silver(self, run_id):
        active = set(self.store.get("manifests/docs.json").values())
        docs = [json.loads(r["body"]) for r in self.store.rows("bronze/documents") if r["revision"] in active]
        self.store.write("silver/documents", typed_rows("documents", docs))
        return {"rows": len(docs)}

    @step("docs_embed")
    def docs_embed(self, run_id, embed_fn, qdrant):
        versions = {"documents": self.store.table("silver/documents").version()}
        if self.store.get("contracts/documents-passed.json") != versions:
            self.check_contracts(run_id, "documents")
        docs = self.store.rows("silver/documents")
        if not qdrant.collection_exists("docs"):
            qdrant.create_collection("docs", vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE))
            for field in ["doc_id", "category", "min_role"]:
                qdrant.create_payload_index("docs", field, models.PayloadSchemaType.KEYWORD)
        keep = set()
        for i in range(0, len(docs), 16):
            batch = docs[i:i + 16]
            vectors = embed_fn([d["title"] + "\n" + d["content"] for d in batch])
            points = []
            for doc, vector in zip(batch, vectors, strict=True):
                if len(vector) != 384:
                    raise ValueError("Expected 384 dimensions")
                pid = point_id_for(doc["id"])
                keep.add(pid)
                points.append(models.PointStruct(id=pid, vector=vector, payload=dict(doc, doc_id=doc["id"])))
            qdrant.upsert("docs", points, wait=True)
        offset = None
        stale = []
        while True:
            records, offset = qdrant.scroll("docs", offset=offset, limit=100, with_payload=False)
            stale.extend(r.id for r in records if r.id not in keep)
            if offset is None:
                break
        if stale:
            qdrant.delete("docs", points_selector=models.PointIdsList(points=stale), wait=True)
        return {"upserted": len(keep), "deleted": len(stale)}
