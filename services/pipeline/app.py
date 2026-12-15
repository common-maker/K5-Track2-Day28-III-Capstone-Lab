import os
from pathlib import Path
from threading import Lock

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from pydantic import BaseModel, Field
from qdrant_client import QdrantClient

from services.common.auth import verify_bearer_token
from .cdc import read_batch
from .engine import LakehouseEngine, ContractViolationError, TOPICS

app = FastAPI()
engine = LakehouseEngine("s3://lake", Path("/app/contracts"), {
    "AWS_ENDPOINT_URL": os.environ["AWS_ENDPOINT_URL"], "AWS_ALLOW_HTTP": "true",
    "AWS_S3_ALLOW_UNSAFE_RENAME": "true", "AWS_REGION": "us-east-1",
    "AWS_ACCESS_KEY_ID": os.environ["AWS_ACCESS_KEY_ID"],
    "AWS_SECRET_ACCESS_KEY": os.environ["AWS_SECRET_ACCESS_KEY"]})
store = engine.store
writer = Lock()


def authorize(authorization: str | None = Header(None)):
    try:
        verify_bearer_token(authorization, os.environ["PIPELINE_TOKEN"])
    except PermissionError:
        raise HTTPException(401, "Invalid bearer token") from None


auth = [Depends(authorize)]


def embed(texts):
    result = httpx.post("http://litellm:4000/v1/embeddings", timeout=120,
                        headers={"Authorization": "Bearer " + os.environ["PIPELINE_LLM_KEY"]},
                        json={"model": "embed", "input": texts, "encoding_format": "float"})
    result.raise_for_status()
    return [d["embedding"] for d in sorted(result.json()["data"], key=lambda d: d["index"])]


class Run(BaseModel):
    airflow_run_id: str = Field(min_length=1, max_length=250)


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/steps/{name}", dependencies=auth)
def execute(name: str, body: Run):
    rid = body.airflow_run_id
    actions = {
        "bronze": lambda: engine.append_bronze_events(read_batch, rid),
        "silver": lambda: engine.build_silver(rid),
        "contract": lambda: engine.check_contracts(rid),
        "gold": lambda: engine.build_gold(rid),
        "publish": lambda: engine.publish(rid, os.environ["INGEST_DSN"]),
        "docs_bronze": lambda: engine.docs_bronze(rid, Path(os.environ["DOCS_DIR"])),
        "docs_silver": lambda: engine.docs_silver(rid),
        "docs_contract": lambda: engine.check_contracts(rid, "documents"),
        "docs_embed": lambda: engine.docs_embed(rid, embed, QdrantClient(
            url="http://qdrant:6333", api_key=os.environ["QDRANT_API_KEY"], timeout=30)),
    }
    if name not in actions:
        raise HTTPException(404, "Unknown step")
    try:
        with writer:
            result = {"step": name, "changed": True, **actions[name]()}
            if name == "bronze":
                result["needs_publish"] = engine.needs_publish()
            return result
    except ContractViolationError as exc:
        return JSONResponse(status_code=422, content={"message": str(exc), "failed": exc.failed})


@app.get("/publication", dependencies=auth)
def publication():
    return store.get("manifests/latest.json") or {}


@app.get("/facts/{account_id}", dependencies=auth)
def facts(account_id: str):
    row = engine.get_account_fact(account_id)
    if not row:
        raise HTTPException(404, "No published account")
    return row


@app.get("/gold/region_summary", dependencies=auth)
def summary():
    manifest = publication()
    if not manifest:
        raise HTTPException(404, "No publication")
    return {"gold_version": manifest["gold_version"],
            "rows": store.rows("gold/region_summary", manifest["region_version"])}


@app.get("/tables", dependencies=auth)
def tables():
    names = ["bronze/cdc", "bronze/documents", "gold/account_facts", "gold/region_summary",
             "silver/documents", *["silver/" + n for n in TOPICS.values()]]
    return {n: {"version": t.version(), "rows": t.count()} for n in names if (t := store.table(n)) is not None}


@app.get("/lineage/events", dependencies=auth)
def events(limit: int = Query(20, ge=1, le=100)):
    entries = [store.get(k) for k in store.keys("lineage/")]
    return sorted(entries, key=lambda e: e["eventTime"], reverse=True)[:limit]
