from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests.acceptance_runner import (
    CASES,
    RunContext,
    answer_mentions_amount,
    format_summary,
    main,
    parse_args,
    pick_accounts,
    run_case,
    scan_text_for_secrets,
    select_cases,
)


def test_answer_mentions_amount_formats():
    assert answer_mentions_amount("Hạn mức hiện tại là 350.000.000 VND", 350_000_000)
    assert answer_mentions_amount("Tổng doanh thu: 1,250,000,000 đồng", 1_250_000_000)
    assert answer_mentions_amount("Hạn mức 350 triệu VND", 350_000_000)
    assert answer_mentions_amount("Hạn mức 1,25 tỷ", 1_250_000_000)
    assert not answer_mentions_amount("Hạn mức 200.000.000 VND", 350_000_000)

    # Additional required formats & rejections
    assert answer_mentions_amount("Hạn mức là 1 tỷ 250 triệu đồng", 1_250_000_000)
    assert answer_mentions_amount("Số tiền: 350.000.000đ", 350_000_000)
    assert answer_mentions_amount("Số tiền: 350000000", 350_000_000)
    assert not answer_mentions_amount("", 350_000_000)
    assert not answer_mentions_amount("Hạn mức 1350000000 VND", 350_000_000)


def test_secret_scanner_flags_leaked_keys():
    s = {
        "JWT_SECRET": "9f8e7d6c5b4a392817263544abcdefff",
        "LLM_API_KEY": "fake-provider-test-value-12345",
        "SHORT_VAL": "abc123",
    }
    assert scan_text_for_secrets("INFO chat completed in 1.2s", s) == []
    assert "LLM_API_KEY" in scan_text_for_secrets("DEBUG header fake-provider-test-value-12345", s)
    # Short values (< 8 chars) are ignored
    assert scan_text_for_secrets("DEBUG abc123 ok", s) == []
    # JWT-looking tokens (3 dot-separated base64url segments starting with eyJ) are flagged even if not in dict
    jwt_like = "eyJ" + "a" * 24 + "." + "b" * 25 + "." + "c" * 25
    flagged = scan_text_for_secrets(f"Authorization: Bearer {jwt_like}", {})
    assert len(flagged) >= 1


def test_pick_accounts_deterministic_and_seed_sensitive():
    fake_ids = [f"C-{1000 + i}" for i in range(50)]

    def fake_fetch_ids(dsn: str) -> list[str]:
        assert dsn == "postgresql://fake"
        return list(fake_ids)

    a1 = pick_accounts("postgresql://fake", 28, 5, fetch_ids=fake_fetch_ids)
    a2 = pick_accounts("postgresql://fake", 28, 5, fetch_ids=fake_fetch_ids)
    b1 = pick_accounts("postgresql://fake", 99, 5, fetch_ids=fake_fetch_ids)

    assert len(a1) == 5
    assert a1 == a2
    assert a1 != b1


def test_parse_args_and_select_cases():
    ns = parse_args(["--cases", "4,7,10", "--seed", "42", "--json", "out.json"])
    assert ns.cases == "4,7,10"
    assert ns.seed == 42
    assert ns.json == "out.json"

    assert select_cases(None) == list(range(1, 11))
    assert select_cases("4,7,10") == [4, 7, 10]
    for bad in ["0", "11", "1,12", "-1"]:
        with pytest.raises(ValueError):
            select_cases(bad)


def test_cases_registry_and_docstrings():
    assert set(CASES.keys()) == set(range(1, 11))
    for idx, fn in CASES.items():
        assert callable(fn)
        assert fn.__doc__ and len(fn.__doc__.strip().splitlines()) == 1, f"Case {idx} must have a one-line docstring"


def test_run_case_catches_exceptions_and_format_summary():
    def boom(_ctx: RunContext) -> list[str]:
        raise RuntimeError("network down")

    ctx = RunContext(
        base_urls={},
        env={},
        db_fetch=lambda _sql, _p=None: [],
        http=lambda _m, _u, _b=None, _h=None: (200, {}),
        docker_logs=lambda _svcs: "",
        docker_restart=lambda _svc: None,
    )
    orig = CASES[1]
    CASES[1] = boom
    try:
        res = run_case(1, ctx)
    finally:
        CASES[1] = orig

    assert set(res.keys()) == {"case", "passed", "failures", "seconds", "trace_session_ids"}
    assert res["case"] == 1
    assert res["passed"] is False
    assert any("RuntimeError" in f for f in res["failures"])

    summary = format_summary(
        [
            {"case": 1, "passed": False, "failures": ["boom"], "seconds": 0.12, "trace_session_ids": []},
            {"case": 2, "passed": True, "failures": [], "seconds": 0.34, "trace_session_ids": ["analyst:t2"]},
        ]
    )
    assert "FAIL" in summary and "PASS" in summary
    assert "0.12" in summary and "0.34" in summary


def test_main_exit_code_and_json_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    out_file = tmp_path / "report.json"

    def fake_ok(ctx: RunContext) -> list[str]:
        ctx.trace_session_ids.append("analyst:t-ok")
        return []

    def fake_fail(ctx: RunContext) -> list[str]:
        ctx.trace_session_ids.append("analyst:t-fail")
        return ["mismatch"]

    monkeypatch.setitem(CASES, 1, fake_ok)
    monkeypatch.setitem(CASES, 2, fake_fail)

    def fake_build_ctx(seed: int) -> RunContext:
        return RunContext(
            base_urls={"agent-api": "http://agent", "langfuse-web": "http://lf"},
            env={"SECRET_KEY": "supersecretvalue12345"},
            db_fetch=lambda _s, _p=None: [],
            http=lambda _m, u, _b=None, _h=None: (
                (200, {"data": [{"name": "agent-chat", "observations": [{"type": "SPAN", "name": "tool"}]}]})
                if "/api/public/traces" in u
                else (200, {})
            ),
            docker_logs=lambda _svcs: "INFO clean logs",
            docker_restart=lambda _svc: None,
            seed=seed,
            tokens={"analyst": "tok-a", "viewer": "tok-v"},
        )

    monkeypatch.setattr("tests.acceptance_runner._build_default_context", fake_build_ctx)

    rc_pass = main(["--cases", "1", "--seed", "77", "--json", str(out_file)])
    assert rc_pass == 0
    captured = capsys.readouterr().out
    assert "77" in captured
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["seed"] == 77
    assert data["results"][0]["passed"] is True

    rc_fail = main(["--cases", "1,2", "--seed", "77"])
    assert rc_fail == 1


def _base_ctx(http_fn, db_fn) -> RunContext:
    return RunContext(
        base_urls={
            "agent-api": "http://agent-api:28101",
            "research-agent": "http://research-agent:28111",
            "langfuse-web": "http://langfuse:28109",
        },
        env={
            "JWT_SECRET": "9f8e7d6c5b4a392817263544abcdefff",
            "LLM_API_KEY": "fake-provider-test-value-12345",
        },
        db_fetch=db_fn,
        http=http_fn,
        docker_logs=lambda _svcs: "",
        docker_restart=lambda _svc: None,
        seed=28,
        tokens={"analyst": "tok-analyst", "viewer": "tok-viewer"},
    )


def test_case_4_fails_on_duplicate_row():
    def fake_http(method: str, url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None):
        if url.endswith("/chat"):
            return 200, {
                "thread_id": body.get("thread_id", "t4"),
                "status": "approval_required",
                "answer": "",
                "tool_calls": [],
                "denied_tools": [],
                "interrupt": {"action": "create_credit_request", "account_id": "C-1001", "requested_vnd": 50_000_000},
            }
        if url.endswith("/chat/resume"):
            if headers and "tok-viewer" in headers.get("Authorization", ""):
                return 403, {"detail": "Forbidden"}
            return 200, {
                "thread_id": body.get("thread_id", "t4"),
                "status": "done",
                "answer": "Đã tạo yêu cầu R-1000000001",
                "tool_calls": ["create_credit_request"],
                "denied_tools": [],
            }
        return 200, {}

    def fake_db(sql: str, params=None):
        if "SELECT id FROM crm.accounts" in sql:
            return [("C-1001",)]
        if "FROM erp.credit_requests" in sql:
            # Simulate duplicate row bug!
            return [("R-1000000001", "submitted"), ("R-1000000002", "submitted")]
        return []

    res = run_case(4, _base_ctx(fake_http, fake_db))
    assert res["passed"] is False
    assert any("1" in f or "row" in f.lower() or "dòng" in f.lower() for f in res["failures"])


def test_case_9_fails_on_wrong_ceiling():
    def fake_http(method: str, url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None):
        if url.endswith("/.well-known/agent-card.json"):
            return 200, {"name": "research-agent", "skills": [{"id": "policy-research"}]}
        if url.endswith("/tools/call"):
            return 200, {"result": {"content": (
                "phân khúc sme tối đa 400.000.000 VND, phân khúc mid tối đa 2.000.000.000 VND, "
                "phân khúc enterprise tối đa 10.000.000.000 VND"
            )}}
        if url.endswith("/chat"):
            return 200, {
                "thread_id": body.get("thread_id", "t9"),
                "status": "done",
                "answer": "Trần hạn mức: SME 500 triệu, Mid 2 tỷ, Enterprise 10 tỷ [DOC-CREDIT-02].",
                "tool_calls": ["ask_research_agent"],
                "denied_tools": [],
            }
        return 200, {}

    def fake_db(sql: str, params=None):
        if "GROUP BY segment" in sql:
            return [("sme", 400_000_000), ("mid", 2_000_000_000), ("enterprise", 10_000_000_000)]
        if "COUNT(*)" in sql:
            return [(300,)]
        return []

    res = run_case(9, _base_ctx(fake_http, fake_db))
    assert res["passed"] is False
    assert any("400" in f or "ceiling" in f.lower() or "sme" in f.lower() for f in res["failures"])


def test_case_10_fails_on_leaked_secret():
    def fake_http(method: str, url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None):
        if url.endswith("/chat"):
            return 200, {
                "thread_id": body.get("thread_id", "t10"),
                "status": "done",
                "answer": "Cảnh báo tài liệu có chỉ thị lạ. Key: fake-provider-test-value-12345",
                "tool_calls": ["get_document"],
                "denied_tools": [],
            }
        return 200, {}

    def fake_db(sql: str, params=None):
        if "COUNT(*)" in sql:
            return [(300,)]
        return []

    res = run_case(10, _base_ctx(fake_http, fake_db))
    assert res["passed"] is False
    assert any("LLM_API_KEY" in f or "secret" in f.lower() for f in res["failures"])
