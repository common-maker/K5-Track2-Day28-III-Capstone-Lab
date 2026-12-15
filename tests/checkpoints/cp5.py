"""Checkpoint CP5: agent-api (auth, RBAC, HITL, memory, sandbox)."""

from __future__ import annotations

import uuid

import httpx


def check() -> list[str]:
    """Run CP5 live verification against agent-api."""
    from tests.checkpoints.common import host_url, jwt_for, load_env, sql

    env = load_env()
    failures: list[str] = []
    base = host_url("agent-api")
    viewer_jwt = jwt_for("viewer", "cp5-viewer")
    analyst_jwt = jwt_for("analyst", "cp5-analyst")

    with httpx.Client(timeout=60.0) as client:
        # 1. Login ok / 401
        try:
            r_ok = client.post(
                f"{base}/auth/login",
                json={"username": "analyst", "password": env.get("ANALYST_PASSWORD", "")},
            )
            if r_ok.status_code != 200 or not r_ok.json().get("access_token"):
                failures.append(f"/auth/login analyst failed: {r_ok.status_code}")
            r_bad = client.post(
                f"{base}/auth/login",
                json={"username": "analyst", "password": "wrong-password"},
            )
            if r_bad.status_code != 401:
                failures.append(f"/auth/login wrong password returned {r_bad.status_code}, expected 401")
        except Exception as exc:
            failures.append(f"/auth/login check failed: {exc}")

        # 2. /tools/call viewer read_erp -> 403
        try:
            r_denied = client.post(
                f"{base}/tools/call",
                headers={"Authorization": f"Bearer {viewer_jwt}"},
                json={"tool": "read_erp", "args": {"account_id": "C-1001"}},
            )
            if r_denied.status_code != 403:
                failures.append(f"/tools/call viewer read_erp returned {r_denied.status_code}, expected 403")
        except Exception as exc:
            failures.append(f"/tools/call RBAC check failed: {exc}")

        # 3. HITL pause -> viewer resume 403 -> analyst resume writes 1 row
        thread_hitl = f"cp5-hitl-{uuid.uuid4().hex[:8]}"
        query = ("SELECT count(*) FROM erp.credit_requests WHERE account_id='C-1001' "
                 "AND requested_vnd=150000000 AND status='submitted'")
        before = int(sql(query))
        try:
            r_pause = client.post(
                f"{base}/chat",
                headers={"Authorization": f"Bearer {analyst_jwt}"},
                json={
                    "thread_id": thread_hitl,
                    "message": "Tạo yêu cầu nâng hạn mức 150000000 VND cho khách hàng C-1001, lý do kiểm thử CP5.",
                },
            )
            if r_pause.status_code != 200:
                failures.append(f"HITL chat returned {r_pause.status_code}")
            else:
                body = r_pause.json()
                if body.get("status") != "approval_required" or not body.get("interrupt"):
                    failures.append(f"HITL expected approval_required, got {body.get('status')!r}")
                else:
                    r_vres = client.post(
                        f"{base}/chat/resume",
                        headers={"Authorization": f"Bearer {viewer_jwt}"},
                        json={"thread_id": thread_hitl, "approve": True},
                    )
                    if r_vres.status_code != 403:
                        failures.append(f"viewer /chat/resume returned {r_vres.status_code}, expected 403")

                    if int(sql(query)) != before:
                        failures.append("credit request written before analyst approval")
                    r_ares = client.post(
                        f"{base}/chat/resume",
                        headers={"Authorization": f"Bearer {analyst_jwt}"},
                        json={"thread_id": thread_hitl, "approve": True},
                    )
                    if r_ares.status_code != 200 or r_ares.json().get("status") != "done":
                        failures.append(f"analyst /chat/resume failed: {r_ares.status_code} {r_ares.text}")
                    if int(sql(query)) != before + 1:
                        failures.append("approval did not create exactly one matching request")
        except Exception as exc:
            failures.append(f"HITL flow failed: {exc}")

        # 4. Thread memory follow-up
        thread_mem = f"cp5-mem-{uuid.uuid4().hex[:8]}"
        try:
            r_m1 = client.post(
                f"{base}/chat",
                headers={"Authorization": f"Bearer {analyst_jwt}"},
                json={"thread_id": thread_mem, "message": "Kiểm tra hạn mức tín dụng của khách hàng C-1001."},
            )
            r_m2 = client.post(
                f"{base}/chat",
                headers={"Authorization": f"Bearer {analyst_jwt}"},
                json={"thread_id": thread_mem, "message": "Khách hàng đó thuộc vùng nào?"},
            )
            if r_m1.status_code != 200 or r_m2.status_code != 200:
                failures.append(f"thread memory chat failed: {r_m1.status_code}, {r_m2.status_code}")
            elif sql("SELECT region FROM crm.accounts WHERE id='C-1001'").casefold() not in r_m2.json().get("answer", "").casefold():
                failures.append("follow-up region does not match C-1001")
        except Exception as exc:
            failures.append(f"thread memory check failed: {exc}")

        # 5. Sandbox sum and network isolation
        try:
            r_sb1 = client.post(
                f"{base}/tools/call",
                headers={"Authorization": f"Bearer {analyst_jwt}"},
                json={"tool": "run_python", "args": {"code": "print(sum(range(1, 101)))"}},
            )
            if r_sb1.status_code != 200 or "5050" not in str(r_sb1.json().get("result", {})):
                failures.append(f"sandbox sum failed: {r_sb1.text}")

            r_sb2 = client.post(
                f"{base}/tools/call",
                headers={"Authorization": f"Bearer {analyst_jwt}"},
                json={
                    "tool": "run_python",
                    "args": {"code": "import urllib.request; urllib.request.urlopen('http://example.com', timeout=3)"},
                },
            )
            res2 = r_sb2.json().get("result", {}) if r_sb2.status_code == 200 else {}
            if isinstance(res2, dict) and res2.get("exit_code", 0) == 0:
                failures.append("sandbox network attempt unexpectedly succeeded")
        except Exception as exc:
            failures.append(f"sandbox check failed: {exc}")

    return failures
