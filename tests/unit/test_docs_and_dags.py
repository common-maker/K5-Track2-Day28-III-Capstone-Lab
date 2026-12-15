from pathlib import Path
from qdrant_client import QdrantClient
from services.pipeline.engine import LakehouseEngine, point_id_for
import json

ROOT = Path(__file__).resolve().parents[2]


def test_docs_embed_upserts_and_deletes(tmp_path: Path):
    docs = tmp_path / "docs"; docs.mkdir()
    for i, role in [(1, "viewer"), (2, "analyst")]:
        (docs / f"d{i}.json").write_text(json.dumps({"id": f"DOC-CREDIT-0{i}", "title": "T", "category": "credit",
                                                     "min_role": role, "content": "Nội dung"}), encoding="utf-8")
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    q = QdrantClient(":memory:")
    fake = lambda texts: [[0.1] * 384 for _ in texts]
    assert eng.docs_bronze("r1", docs)["changed"] is True
    assert eng.docs_bronze("r1b", docs)["changed"] is False
    eng.docs_silver("r1"); eng.check_contracts("r1", scope="documents")
    assert eng.docs_embed("r1", fake, q)["upserted"] == 2
    (docs / "d2.json").unlink()
    eng.docs_bronze("r2", docs); eng.docs_silver("r2"); eng.docs_embed("r2", fake, q)
    assert q.count("docs").count == 1
    assert point_id_for("DOC-CREDIT-01") == point_id_for("DOC-CREDIT-01")


def test_lakehouse_dag_does_not_retry_contract_failure():
    src = (ROOT / "airflow/dags/dag_lakehouse.py").read_text(encoding="utf-8")
    helper = (ROOT / "airflow/dags/day28_http.py").read_text(encoding="utf-8")
    assert "ShortCircuitOperator" in src and "raise AirflowFailException" in helper
    assert "max_active_runs=1" in src and '"* * * * *"' in src
