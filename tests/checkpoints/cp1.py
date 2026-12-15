import httpx
from scripts.cli import compose
from .common import compose_exec, load_env, host_url, sql


def check():
    env = load_env()
    errors = []

    def expect(ok, name):
        if not ok:
            errors.append(name)
        else:
            print("ok", name, flush=True)

    expect("accepting" in compose_exec("postgres", "pg_isready", "-U", "postgres"), "pg_isready")
    expect(sql("select extname from pg_extension where extname='vector'") == "vector", "vector")
    expect(sql("show wal_level") == "logical", "logical WAL")
    buckets = compose("run", "--rm", "--no-deps", "minio-init", "python", "/init.py", "--check", capture=True)
    expect(all(name + " OK" in buckets for name in ("lake", "artifacts", "langfuse")), "MinIO buckets")
    url = host_url("qdrant") + "/collections"
    expect(httpx.get(url).status_code in (401, 403), "Qdrant denies anonymous")
    expect(httpx.get(url, headers={"api-key": env["QDRANT_API_KEY"]}).status_code == 200, "Qdrant authorized")
    with httpx.Client(base_url=host_url("litellm"), timeout=180) as client:
        expect(client.get("/health/liveliness").status_code == 200, "LiteLLM")
        client.headers["Authorization"] = "Bearer sk-invalid"
        expect(client.get("/v1/models").status_code == 401, "invalid key denied")
        client.headers["Authorization"] = "Bearer " + env["PIPELINE_LLM_KEY"]
        response = client.post("/v1/embeddings", json={"model": "embed", "input": ["tín dụng"]})
        expect(response.is_success and len(response.json()["data"][0]["embedding"]) == 384, "embedding 384")
        client.headers["Authorization"] = "Bearer " + env["METRICS_LLM_KEY"]
        response = client.get("/metrics/")
        expect(response.status_code == 200 and any(line.startswith("litellm_")
               for line in response.text.splitlines()), "metrics")
        client.headers["Authorization"] = "Bearer " + env["AGENT_API_LLM_KEY"]
        response = client.post("/v1/chat/completions", json={"model": "llm", "max_tokens": 16,
                                "messages": [{"role": "user", "content": "Trả lời OK"}]})
        expect(response.is_success and response.json()["choices"][0]["message"]["content"], "llm")
    return errors
