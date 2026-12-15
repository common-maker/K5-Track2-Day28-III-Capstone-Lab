import ast
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

FIXED_DAY28_METRICS = {
    "day28_agent_chats_total",
    "day28_agent_chat_seconds",
    "day28_agent_chat_seconds_bucket",
    "day28_agent_chat_seconds_count",
    "day28_agent_chat_seconds_sum",
    "day28_agent_tool_denied_total",
    "day28_pipeline_steps_total",
    "day28_pipeline_gold_version",
    "day28_pipeline_published_seconds",
    "day28_pipeline_cdc_delay_seconds",
    "day28_sandbox_runs_total",
    "day28_a2a_tasks_total",
}

EXPECTED_TARGETS = {
    "agent-api": ("agent-api:8000", "/metrics"),
    "litellm": ("litellm:4000", "/metrics/"),
    "mcp-data": ("mcp-data:8000", "/metrics"),
    "mcp-knowledge": ("mcp-knowledge:8000", "/metrics"),
    "mcp-actions": ("mcp-actions:8000", "/metrics"),
    "pipeline": ("pipeline:8000", "/metrics"),
    "research-agent": ("research-agent:8000", "/metrics"),
    "sandbox-runner": ("sandbox-runner:8090", "/metrics"),
    "qdrant": ("qdrant:6333", "/metrics"),
    "prometheus": ("prometheus:9090", "/metrics"),
}


def test_prometheus_targets_and_slo_rules():
    prom = yaml.safe_load((ROOT / "infra/prometheus/prometheus.yml").read_text(encoding="utf-8"))
    jobs = {sc["job_name"]: sc for sc in prom["scrape_configs"]}
    assert len(jobs) >= 10 and jobs["litellm"]["metrics_path"] == "/metrics/"
    assert prom["global"]["scrape_interval"] == "10s"
    assert "slo.yaml" in prom.get("rule_files", [])
    assert set(jobs.keys()) == set(EXPECTED_TARGETS.keys())
    for job_name, (expected_target, expected_path) in EXPECTED_TARGETS.items():
        sc = jobs[job_name]
        targets = [t for sc_cfg in sc["static_configs"] for t in sc_cfg["targets"]]
        assert targets == [expected_target]
        assert sc.get("metrics_path", "/metrics") == expected_path

    slo_text = (ROOT / "infra/prometheus/slo.yaml").read_text(encoding="utf-8")
    for name in ["availability_1h", "latency_p95_5m", "PipelineStalled", "PipelineErrors", "ScrapeDown"]:
        assert name in slo_text
    stalled = slo_text.split("PipelineStalled")[1][:400]
    assert 'step="bronze"' in stalled and "published_seconds" not in stalled

    slo = yaml.safe_load(slo_text)
    rules = [r for g in slo["groups"] for r in g["rules"]]
    records = {r["record"]: r for r in rules if "record" in r}
    alerts = {r["alert"]: r for r in rules if "alert" in r}
    assert {"availability_1h", "latency_p95_5m"} <= set(records.keys())
    assert {"PipelineStalled", "PipelineErrors", "ScrapeDown"} <= set(alerts.keys())

    avail_alerts = [r for r in alerts.values() if "availability_1h" in r["expr"]]
    assert len(avail_alerts) == 1
    assert "0.99" in avail_alerts[0]["expr"] and ">= 10" in avail_alerts[0]["expr"]

    lat_alerts = [r for r in alerts.values() if "latency_p95_5m" in r["expr"]]
    assert len(lat_alerts) == 1
    assert "> 20" in lat_alerts[0]["expr"] and ">= 5" in lat_alerts[0]["expr"]

    assert 'increase(day28_pipeline_steps_total{step="bronze",outcome="ok"}[15m]) == 0' in alerts["PipelineStalled"]["expr"]
    assert alerts["ScrapeDown"]["expr"].strip() == "up == 0"
    assert alerts["ScrapeDown"].get("for") == "1m"


def test_grafana_dashboard_has_at_least_12_panels():
    dash = json.loads((ROOT / "infra/grafana/dashboards/day28-overview.json").read_text(encoding="utf-8"))
    assert len(dash["panels"]) >= 12 and dash["uid"] == "day28-overview"
    assert dash.get("schemaVersion", 0) >= 39

    ids = [p["id"] for p in dash["panels"]]
    assert len(ids) == len(set(ids))

    ds_cfg = yaml.safe_load((ROOT / "infra/grafana/provisioning/datasources/ds.yaml").read_text(encoding="utf-8"))
    ds_uids = {d["uid"] for d in ds_cfg["datasources"]}
    assert len(ds_uids) >= 1

    dash_prov = yaml.safe_load((ROOT / "infra/grafana/provisioning/dashboards/dash.yaml").read_text(encoding="utf-8"))
    assert len(dash_prov["providers"]) >= 1

    for panel in dash["panels"]:
        if "datasource" in panel and isinstance(panel["datasource"], dict):
            assert panel["datasource"].get("uid") in ds_uids
        for target in panel.get("targets", []):
            if "datasource" in target and isinstance(target["datasource"], dict):
                assert target["datasource"].get("uid") in ds_uids
            expr = target.get("expr", "")
            assert expr
            day28_refs = re.findall(r"\bday28_[a-zA-Z0-9_]+", expr)
            for m in day28_refs:
                assert m in FIXED_DAY28_METRICS, f"Unexpected day28 metric {m} in {expr}"
            # Ensure every expr uses at least one allowed metric
            has_allowed = bool(day28_refs) or bool(re.search(r"\blitellm_[a-zA-Z0-9_]+", expr)) or bool(re.search(r"\bup\b", expr))
            assert has_allowed, f"No allowed metric in expr: {expr}"


def test_compose_obs_services_ports_limits_and_env():
    obs = yaml.safe_load((ROOT / "compose/obs.yaml").read_text(encoding="utf-8"))
    services = obs["services"]
    expected_services = {"clickhouse", "redis", "langfuse-web", "langfuse-worker", "prometheus", "grafana", "litellm"}
    assert set(services.keys()) == expected_services

    expected_limits = {
        "clickhouse": "1200m",
        "redis": "192m",
        "langfuse-web": "1792m",
        "langfuse-worker": "768m",
        "prometheus": "384m",
        "grafana": "384m",
    }
    expected_ports = {
        "prometheus": "127.0.0.1:28106:9090",
        "grafana": "127.0.0.1:28105:3000",
        "langfuse-web": "127.0.0.1:28109:3000",
    }
    allowed_deps = {"clickhouse", "redis", "langfuse-web", "langfuse-worker", "prometheus", "grafana", "postgres", "minio"}
    forbidden_deps = {"pipeline", "agent-api"}

    for svc_name, mem_limit in expected_limits.items():
        svc = services[svc_name]
        assert svc["mem_limit"] == mem_limit
        assert "healthcheck" in svc and "test" in svc["healthcheck"]
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:")
        if svc_name in expected_ports:
            assert expected_ports[svc_name] in [str(p) for p in svc.get("ports", [])]
        deps = svc.get("depends_on", {})
        dep_names = set(deps.keys()) if isinstance(deps, dict) else set(deps)
        assert not (dep_names & forbidden_deps)
        assert dep_names <= allowed_deps

    # Verify Langfuse env references (no secret literals)
    for lf_name in ("langfuse-web", "langfuse-worker"):
        env = services[lf_name]["environment"]
        assert "langfuse" in env["DATABASE_URL"] and "${LANGFUSE_DB_PASSWORD}" in env["DATABASE_URL"]
        assert "${REDIS_PASSWORD}" in env["REDIS_AUTH"]
        assert "${CLICKHOUSE_PASSWORD}" in env["CLICKHOUSE_PASSWORD"]
        assert env["LANGFUSE_S3_EVENT_UPLOAD_BUCKET"] == "langfuse"
        assert env["LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT"] == "http://minio:9000"
        assert env["LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID"] == "day28"
        assert env["LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY"] == "${MINIO_ROOT_PASSWORD}"
        assert env["NEXTAUTH_SECRET"] == "${LANGFUSE_NEXTAUTH_SECRET}"
        assert env["SALT"] == "${LANGFUSE_SALT}"
        assert env["ENCRYPTION_KEY"] == "${LANGFUSE_ENCRYPTION_KEY}"

    web_env = services["langfuse-web"]["environment"]
    for key in [
        "LANGFUSE_INIT_ORG_ID",
        "LANGFUSE_INIT_ORG_NAME",
        "LANGFUSE_INIT_PROJECT_ID",
        "LANGFUSE_INIT_PROJECT_NAME",
        "LANGFUSE_INIT_PROJECT_PUBLIC_KEY",
        "LANGFUSE_INIT_PROJECT_SECRET_KEY",
        "LANGFUSE_INIT_USER_EMAIL",
        "LANGFUSE_INIT_USER_NAME",
        "LANGFUSE_INIT_USER_PASSWORD",
    ]:
        assert key in web_env

    # Grafana env and mounts
    graf_env = services["grafana"]["environment"]
    assert graf_env["GF_SECURITY_ADMIN_PASSWORD"] == "${GRAFANA_ADMIN_PASSWORD}"
    assert str(graf_env["GF_AUTH_ANONYMOUS_ENABLED"]).lower() == "false"
    assert any(":ro" in str(v) for v in services["grafana"]["volumes"])
    assert any(":ro" in str(v) for v in services["prometheus"]["volumes"])

    # LiteLLM override
    litellm_svc = services["litellm"]
    assert set(litellm_svc.keys()) == {"environment"}
    assert litellm_svc["environment"] == {
        "LANGFUSE_HOST": "http://langfuse-web:3000",
        "LANGFUSE_PUBLIC_KEY": "${LANGFUSE_INIT_PROJECT_PUBLIC_KEY}",
        "LANGFUSE_SECRET_KEY": "${LANGFUSE_INIT_PROJECT_SECRET_KEY}",
    }


def test_cp6_checkpoint_module_structure():
    cp6_path = ROOT / "tests/checkpoints/cp6.py"
    source = cp6_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    func_names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert "check" in func_names
    # Ensure no top-level import from tests.checkpoints.common (must be lazy)
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "tests.checkpoints.common":
            raise AssertionError("tests.checkpoints.common must be imported lazily inside check()")
