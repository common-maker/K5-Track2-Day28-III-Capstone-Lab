import json
from pathlib import Path
import pytest
from services.pipeline.engine import ContractViolationError, LakehouseEngine
from services.common.schemas import ACCOUNT_FACT_KEYS

ROOT = Path(__file__).resolve().parents[2]


def ev(topic, off, key, op, after):
    return {"topic": topic, "partition": 0, "offset_id": off, "key_id": key, "op": op,
            "after_json": json.dumps(after, ensure_ascii=False) if after else None, "source_ms": 1000 + off}


def acct(i, credit, seg="sme"):
    return {"id": i, "display_name": f"CT {i}", "region": "Đông Nam Bộ", "segment": seg,
            "status": "active", "credit_vnd": credit, "updated_at": "2026-01-01T00:00:00Z"}


def order(i, amt, status):
    return {"id": i, "account_id": "C-1001", "amount_vnd": amt, "status": status, "updated_at": "2026-01-01T00:00:00Z"}


def test_silver_dedupe_delete_and_replay(tmp_path: Path):
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    events = [
        ev("vin.crm.accounts", 1, "C-1001", "c", acct("C-1001", 100_000_000)),
        ev("vin.crm.accounts", 2, "C-1001", "u", acct("C-1001", 200_000_000)),
        ev("vin.crm.accounts", 3, "C-1002", "c", acct("C-1002", 50_000_000)),
        ev("vin.crm.accounts", 4, "C-1002", "d", None),
        ev("vin.crm.accounts", 5, "C-1002", "tombstone", None),
        ev("vin.erp.orders", 1, "O-1", "c", order("O-1", 30_000_000, "confirmed")),
        ev("vin.erp.orders", 2, "O-2", "c", order("O-2", 20_000_000, "paid")),
        ev("vin.erp.orders", 3, "O-3", "c", order("O-3", 99_000_000, "draft")),
        ev("vin.erp.credit_requests", 1, "R-1", "c", {"id": "R-1", "account_id": "C-1001", "requested_vnd": 50_000_000,
           "reason": "Mở rộng", "status": "submitted", "idempotency_key": "idem-12345", "updated_at": "2026-01-01T00:00:00Z"}),
    ]
    assert eng.append_bronze_events(events, "t1") == {"changed": True, "rows": 9}
    assert eng.append_bronze_events(events, "t1-replay")["changed"] is False

    assert eng.append_bronze_events([], "retry")["changed"] is False
    assert eng.needs_publish()
    eng.build_silver("t1")
    assert eng.needs_publish()
    assert eng.check_contracts("t1")["ok"] is True   # no documents needed for lakehouse scope
    eng.build_gold("t1")
    eng.publish("t1", dsn=None)
    assert not eng.needs_publish()
    c1 = eng.get_account_fact("C-1001")
    assert tuple(c1) == ACCOUNT_FACT_KEYS
    assert c1["credit_vnd"] == 200_000_000
    assert c1["confirmed_orders_count"] == 2
    assert c1["confirmed_total_vnd"] == 50_000_000
    assert c1["open_credit_requests_count"] == 1
    assert eng.get_account_fact("C-1002") is None


def test_contract_violation_keeps_published_gold(tmp_path: Path):
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    eng.append_bronze_events([ev("vin.crm.accounts", 1, "C-1001", "c", acct("C-1001", 200_000_000)),
                              ev("vin.erp.orders", 1, "O-1", "c", order("O-1", 10_000_000, "paid")),
                              ev("vin.erp.credit_requests", 1, "R-1", "c", {"id": "R-1", "account_id": "C-1001",
                                 "requested_vnd": 1_000_000, "reason": "x", "status": "approved",
                                 "idempotency_key": "idem-00001", "updated_at": "2026-01-01T00:00:00Z"})], "t1")
    eng.build_silver("t1"); eng.check_contracts("t1"); eng.build_gold("t1"); eng.publish("t1", dsn=None)

    eng.append_bronze_events([ev("vin.crm.accounts", 2, "C-1001", "u", acct("C-1001", 900_000_000))], "t2")
    eng.build_silver("t2")
    with pytest.raises(ContractViolationError) as exc:
        eng.check_contracts("t2")
    assert any("cap" in f["check"] for f in exc.value.failed)
    assert eng.get_account_fact("C-1001")["credit_vnd"] == 200_000_000
    assert list((tmp_path / "lake" / "quarantine").rglob("*.json"))
    with pytest.raises(ContractViolationError):
        eng.build_gold("t2")
    with pytest.raises(ContractViolationError):
        eng.publish("t2", dsn=None)
    eng.append_bronze_events([ev("vin.crm.accounts", 3, "C-1001", "u", acct("C-1001", 300_000_000))], "t3")
    eng.build_silver("t3")
    eng.check_contracts("t3")
    eng.build_gold("t3")
    assert eng.get_account_fact("C-1001")["credit_vnd"] == 200_000_000
    eng.publish("t3", dsn=None)
    assert eng.get_account_fact("C-1001")["credit_vnd"] == 300_000_000


def test_bronze_retry_tracks_unpublished_snapshot(tmp_path):
    eng = LakehouseEngine(str(tmp_path / "lake"), ROOT / "contracts")
    assert not eng.needs_publish()
    eng.append_bronze_events([ev("vin.crm.accounts", 0, "C-1001", "c", acct("C-1001", 1))], "a")
    assert eng.needs_publish()
    eng.append_bronze_events([], "b")
    assert eng.needs_publish()
    eng.store.put("manifests/latest.json", {"bronze_version": 0})
    assert not eng.needs_publish()
    eng.append_bronze_events([ev("vin.crm.accounts", 1, "C-1001", "u", acct("C-1001", 2))], "c")
    assert eng.needs_publish()
