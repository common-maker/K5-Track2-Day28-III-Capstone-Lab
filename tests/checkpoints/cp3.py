from uuid import uuid4

import httpx

from .common import compose_exec, host_url, load_env, sql
from .cp2 import new_account, wait_for


def check():
    if sql("SELECT count(*) FROM crm.accounts") == "0":
        return ["C1 dataset and CP2 required"]
    env = load_env()
    with httpx.Client(base_url=host_url("pipeline"), timeout=120,
                      headers={"Authorization": "Bearer " + env["PIPELINE_TOKEN"]}) as api:
        def get(url):
            return api.get(url).raise_for_status().json()

        def version():
            return get("/publication").get("gold_version", -1)

        def quarantine():
            return int(compose_exec("pipeline", "python", "-c",
                                    "from services.pipeline.app import store; print(len(store.keys('quarantine/')))"))

        def contract_failed():
            state = sql_airflow()
            return state == "contract_check:failed,silver_to_gold:upstream_failed"

        def sql_airflow():
            return compose_exec("postgres", "psql", "-U", "postgres", "-d", "airflow", "-XAtqc",
                """SELECT string_agg(task_id||':'||state, ',' ORDER BY task_id) FROM task_instance
                   WHERE dag_id='lakehouse' AND task_id IN ('contract_check','silver_to_gold')
                   AND run_id=(SELECT run_id FROM dag_run WHERE dag_id='lakehouse'
                               ORDER BY execution_date DESC LIMIT 1)""")

        initial = version()
        key = new_account()
        url = "/facts/" + key
        try:
            if not wait_for(lambda: version() > initial and api.get(url).is_success, 150):
                return ["fresh account not published"]
            start = version()
            sql(f"UPDATE crm.accounts SET credit_vnd=2000000, updated_at=now() WHERE id='{key}'")
            if not wait_for(lambda: version() > start and get(url)["credit_vnd"] == 2000000, 150):
                return ["source update not published"]
            stable, before = version(), quarantine()
            print("Gold after source update", stable)
            sql(f"UPDATE crm.accounts SET credit_vnd=900000000, updated_at=now() WHERE id='{key}'")
            if not wait_for(contract_failed, 150) or version() != stable or quarantine() <= before:
                return ["contract gate, quarantine or Gold isolation"]
            if get(url)["credit_vnd"] != 2000000:
                return ["invalid credit published"]
            sql(f"UPDATE crm.accounts SET credit_vnd=3000000, updated_at=now() WHERE id='{key}'")
            if not wait_for(lambda: version() > stable and get(url)["credit_vnd"] == 3000000, 150):
                return ["corrected credit not republished"]
            print("Gold protected and restored", version())
        finally:
            sql(f"DELETE FROM crm.accounts WHERE id='{key}'")
        if not wait_for(lambda: api.get(url).status_code == 404, 150):
            return ["deleted account still visible"]
        before = get("/tables")["bronze/cdc"]["rows"]
        for _ in range(2):
            api.post("/steps/bronze", json={"airflow_run_id": str(uuid4())}).raise_for_status()
        if before != get("/tables")["bronze/cdc"]["rows"]:
            return ["bronze replay changed row count"]
        print("Delete and replay verified", before)
        for step in ("docs_bronze", "docs_silver", "docs_contract", "docs_embed"):
            api.post("/steps/" + step, json={"airflow_run_id": "cp3-documents"}).raise_for_status()
        response = httpx.post(host_url("litellm") + "/v1/embeddings",
            headers={"Authorization": "Bearer " + env["PIPELINE_LLM_KEY"]}, timeout=60,
            json={"model": "embed", "input": ["Ai được phê duyệt hạn mức tín dụng?"]}).raise_for_status()
        hits = httpx.post(host_url("qdrant") + "/collections/docs/points/query",
            headers={"api-key": env["QDRANT_API_KEY"]},
            json={"query": response.json()["data"][0]["embedding"], "limit": 1,
                  "with_payload": True}).raise_for_status().json()["result"]["points"]
        if not hits or hits[0]["payload"].get("category") != "credit":
            return ["document search"]
    return []
