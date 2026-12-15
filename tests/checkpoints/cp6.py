import subprocess
import time
from uuid import uuid4

import httpx


def _compose_action(action: str, service: str) -> None:
    subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            "vin-day28",
            "-f",
            "compose.yaml",
            "-f",
            "compose/data.yaml",
            "-f",
            "compose/agents.yaml",
            "-f",
            "compose/obs.yaml",
            action,
            service,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _has_tool_span(observations: list[dict]) -> bool:
    for obs in observations:
        obs_type = str(obs.get("type", "")).upper()
        name = str(obs.get("name", "")).lower()
        if obs_type == "SPAN" and ("tool" in name or name.startswith("mcp_") or name in {
            "describe_dataset",
            "read_crm",
            "read_erp",
            "query_gold",
            "get_lineage",
            "search_documents",
            "get_document",
            "run_python",
            "ask_research_agent",
        }):
            return True
    return False


def check() -> list[str]:
    from tests.checkpoints.common import host_url, jwt_for, load_env

    errors: list[str] = []
    env = load_env()
    prom_url = host_url("prometheus")
    grafana_url = host_url("grafana")
    langfuse_url = host_url("langfuse-web")
    agent_url = host_url("agent-api")

    with httpx.Client(timeout=15.0) as client:
        # 1. Prometheus 10/10 targets up
        try:
            targets_resp = client.get(f"{prom_url}/api/v1/targets")
            targets_resp.raise_for_status()
            active = targets_resp.json()["data"]["activeTargets"]
            up_jobs = [t for t in active if t.get("health") == "up"]
            if len(active) < 10 or len(up_jobs) < 10:
                errors.append(f"Prometheus targets up: {len(up_jobs)}/{len(active)} (expected >= 10/10)")
        except Exception as exc:
            errors.append(f"Prometheus targets check failed: {exc}")

        # 2. Prometheus rules loaded
        try:
            rules_resp = client.get(f"{prom_url}/api/v1/rules")
            rules_resp.raise_for_status()
            groups = rules_resp.json()["data"]["groups"]
            rule_names = {r["name"] for g in groups for r in g.get("rules", [])}
            expected_rules = {"availability_1h", "latency_p95_5m", "PipelineStalled", "PipelineErrors", "ScrapeDown"}
            missing = expected_rules - rule_names
            if missing:
                errors.append(f"Missing Prometheus rules: {sorted(missing)}")
        except Exception as exc:
            errors.append(f"Prometheus rules check failed: {exc}")

        # 3. Grafana dashboard >= 12 panels and >= 8 return data
        try:
            dash_resp = client.get(
                f"{grafana_url}/api/dashboards/uid/day28-overview",
                auth=("admin", env["GRAFANA_ADMIN_PASSWORD"]),
            )
            dash_resp.raise_for_status()
            panels = dash_resp.json()["dashboard"]["panels"]
            if len(panels) < 12:
                errors.append(f"Grafana dashboard has {len(panels)} panels (expected >= 12)")
            panels_with_data = 0
            for panel in panels:
                has_data = False
                for target in panel.get("targets", []):
                    expr = target.get("expr")
                    if not expr:
                        continue
                    q_resp = client.get(f"{prom_url}/api/v1/query", params={"query": expr})
                    if q_resp.status_code == 200 and q_resp.json().get("data", {}).get("result"):
                        has_data = True
                        break
                if has_data:
                    panels_with_data += 1
            if panels_with_data < 8:
                errors.append(f"Grafana panels returning data: {panels_with_data} (expected >= 8)")
        except Exception as exc:
            errors.append(f"Grafana dashboard check failed: {exc}")

        # 4. One /chat -> Langfuse trace agent-chat with >= 1 tool span
        try:
            thread_id = f"cp6-{uuid4().hex[:8]}"
            token = jwt_for("analyst", sub="analyst")
            chat_resp = client.post(
                f"{agent_url}/chat",
                headers={"Authorization": f"Bearer {token}"},
                json={"message": "Hạn mức tín dụng của C-1001 là bao nhiêu?", "thread_id": thread_id},
                timeout=60.0,
            )
            chat_resp.raise_for_status()

            lf_auth = (env["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"], env["LANGFUSE_INIT_PROJECT_SECRET_KEY"])
            session_id = f"analyst:{thread_id}"
            found_trace = None
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                tr_resp = client.get(
                    f"{langfuse_url}/api/public/traces",
                    params={"sessionId": session_id},
                    auth=lf_auth,
                )
                if tr_resp.status_code == 200:
                    traces = tr_resp.json().get("data", [])
                    matching = [t for t in traces if t.get("name") == "agent-chat"]
                    if matching:
                        found_trace = matching[0]
                        break
                time.sleep(2.0)

            if not found_trace:
                errors.append(f"Langfuse trace 'agent-chat' not found for sessionId={session_id}")
            else:
                detail_resp = client.get(
                    f"{langfuse_url}/api/public/traces/{found_trace['id']}",
                    auth=lf_auth,
                )
                detail_resp.raise_for_status()
                observations = detail_resp.json().get("observations", [])
                if not _has_tool_span(observations):
                    errors.append(f"Langfuse trace {found_trace['id']} has no tool span")
        except Exception as exc:
            errors.append(f"Langfuse trace check failed: {exc}")

        # 5. Stop pipeline -> ScrapeDown firing within 90s -> start -> resolved
        stopped = False
        try:
            _compose_action("stop", "pipeline")
            stopped = True
            firing = False
            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline:
                al_resp = client.get(f"{prom_url}/api/v1/alerts")
                if al_resp.status_code == 200:
                    alerts = al_resp.json().get("data", {}).get("alerts", [])
                    if any(
                        a.get("labels", {}).get("alertname") == "ScrapeDown"
                        and a.get("labels", {}).get("job") == "pipeline"
                        and a.get("state") == "firing"
                        for a in alerts
                    ):
                        firing = True
                        break
                time.sleep(5.0)
            if not firing:
                errors.append("ScrapeDown for pipeline did not fire within 90s after stop")
        except Exception as exc:
            errors.append(f"ScrapeDown stop/fire check failed: {exc}")
        finally:
            if stopped:
                try:
                    _compose_action("start", "pipeline")
                except Exception as exc:
                    errors.append(f"Failed to restart pipeline: {exc}")

        if stopped:
            resolved = False
            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline:
                al_resp = client.get(f"{prom_url}/api/v1/alerts")
                if al_resp.status_code == 200:
                    alerts = al_resp.json().get("data", {}).get("alerts", [])
                    still_firing = any(
                        a.get("labels", {}).get("alertname") == "ScrapeDown"
                        and a.get("labels", {}).get("job") == "pipeline"
                        and a.get("state") == "firing"
                        for a in alerts
                    )
                    if not still_firing:
                        resolved = True
                        break
                time.sleep(5.0)
            if not resolved:
                errors.append("ScrapeDown for pipeline did not resolve within 90s after start")

    return errors
