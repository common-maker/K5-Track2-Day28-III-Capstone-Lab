import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml
from dotenv import dotenv_values, set_key

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts import stack_lock
from infra.litellm.render_config import render_litellm_config

REQUIRED_SECRETS = tuple(name for name, value in dotenv_values(ROOT / ".env.example").items()
                         if not value and not name.startswith("LLM_"))
BUDGETS = {"METRICS_LLM_KEY": 0.0, "AGENT_API_LLM_KEY": 1.0, "RESEARCH_AGENT_LLM_KEY": 0.5,
           "PIPELINE_LLM_KEY": 0.2, "MCP_KNOWLEDGE_LLM_KEY": 0.2}


def init_env(root, mode="cloud"):
    path = root / ".env"
    env = dotenv_values(path)
    defaults = dict(LLM_MODE=mode, LOCAL_LLM_MODEL="qwen2.5:3b", LOCAL_LLM_GPU="auto",
                    OLLAMA_CONTEXT_LENGTH="32768", SEED="28",
                    LANGFUSE_HOST="http://langfuse-web:3000")
    for name in REQUIRED_SECRETS:
        prefix = "sk-" if name in BUDGETS or name == "LITELLM_MASTER_KEY" else ""
        if name.startswith("LANGFUSE_INIT_PROJECT_"):
            prefix = "pk-lf-" if "PUBLIC" in name else "sk-lf-"
        defaults[name] = prefix + secrets.token_hex(32 if name == "LANGFUSE_ENCRYPTION_KEY" else 16)
    for name, value in defaults.items():
        if not env.get(name):
            set_key(str(path), name, value, quote_mode="never")
            env[name] = value
    return dict(env)


def validate_llm_mode_env(env, llm_env):
    if env["LLM_MODE"] == "cloud":
        for key in ("LLM_API_KEY", "LLM_MODEL"):
            if not (llm_env.get(key) or "").strip():
                raise RuntimeError(f"Missing {key} in .llm.env")
    elif env["LLM_MODE"] != "local" or not env.get("LOCAL_LLM_MODEL"):
        raise RuntimeError("Check LLM_MODE and LOCAL_LLM_MODEL")


def check_docker_memory(min_gib=11.0):
    size = int(subprocess.check_output(["docker", "info", "--format", "{{.MemTotal}}"]))
    if size < min_gib * 2**30:
        raise RuntimeError("Docker RAM too low. Set .wslconfig [wsl2] memory=12GB, swap=8GB and restart WSL.")


def has_nvidia_gpu():
    if not shutil.which("nvidia-smi"):
        return False
    try:
        smi = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=5)
        if smi.returncode != 0 or not smi.stdout.strip():
            return False
        info = subprocess.run(["docker", "info", "--format", "{{json .Runtimes}}"],
                              capture_output=True, text=True, timeout=5)
        if info.returncode != 0 or not info.stdout.strip():
            return False
        runtimes = json.loads(info.stdout)
        return isinstance(runtimes, dict) and "nvidia" in runtimes
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def use_local_llm_gpu(env=None):
    raw = os.getenv("LOCAL_LLM_GPU")
    if raw is None or not raw.strip():
        raw = (env or {}).get("LOCAL_LLM_GPU") or "auto"
    val = str(raw).strip().lower()
    if val in ("0", "false", "no", "off", "cpu"):
        return False
    if val in ("1", "true", "yes", "on", "gpu", "nvidia"):
        return True
    if val in ("", "auto"):
        return has_nvidia_gpu()
    raise RuntimeError(f"Invalid LOCAL_LLM_GPU: {raw}")


def compose_files(root):
    return ["compose.yaml", *(p.relative_to(root).as_posix() for p in sorted((root / "compose").glob("*.yaml")))]


def compose(*args, capture=False):
    stack_lock.require_holder(os.getenv("VIN_LANE"))
    env = dotenv_values(ROOT / ".env")
    files = list(compose_files(ROOT))
    flags = []
    if env.get("LLM_MODE") == "local":
        if (ROOT / "compose.gpu.yaml").is_file() and use_local_llm_gpu(env):
            files.append("compose.gpu.yaml")
        flags.extend(["--profile", "local-llm"])
    file_flags = [arg for name in files for arg in ("-f", name)]
    return subprocess.run(["docker", "compose", "-p", "vin-day28", *file_flags, *flags, *args],
                          cwd=ROOT, check=True, text=True, stdout=subprocess.PIPE if capture else None).stdout


def prepare_scrape_keys(root, env):
    folder = root / ".work" / "prometheus"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ("QDRANT_READ_ONLY_KEY", "METRICS_LLM_KEY"):
        path = folder / name
        if not path.exists() or path.read_text() != env[name]:
            path.write_text(env[name], encoding="ascii")


def provision_keys(env):
    base = "http://127.0.0.1:28108"
    with httpx.Client(base_url=base, headers={"Authorization": "Bearer " + env["LITELLM_MASTER_KEY"]}) as client:
        registry = client.get("/v1/mcp/server").raise_for_status().json()
        expected = {"mcp_data", "mcp_knowledge", "mcp_actions"}
        servers = {s["server_name"]: s["server_id"] for s in registry if s["server_name"] in expected}
        if set(servers) != expected:
            raise RuntimeError("Incomplete MCP registry")
        for name, budget in BUDGETS.items():
            key = env[name]
            headers = {"Authorization": "Bearer " + key}
            info = client.get("/key/info", headers=headers)
            grants = {"mcp_servers": sorted(servers.values())} if name == "AGENT_API_LLM_KEY" else {}
            if info.is_success:
                if name == "METRICS_LLM_KEY" and client.get("/metrics/", headers=headers).status_code == 401:
                    client.post("/key/update", json={"key": key, "allowed_routes": ["/metrics/"]}).raise_for_status()
                if grants:
                    visible = client.get("/v1/mcp/server", headers=headers).raise_for_status().json()
                    if not set(servers.values()).issubset({s["server_id"] for s in visible}):
                        client.post("/key/update", json={"key": key, "object_permission": grants}).raise_for_status()
                continue
            models = ["embed"] if name in ("PIPELINE_LLM_KEY", "MCP_KNOWLEDGE_LLM_KEY") else ["llm"]
            if name == "METRICS_LLM_KEY":
                models = ["metrics-only"]
            payload = dict(key=key, models=models, max_budget=budget)
            if name == "METRICS_LLM_KEY":
                payload["allowed_routes"] = ["/metrics/"]
            if grants:
                payload["object_permission"] = grants
            client.post("/key/generate", json=payload).raise_for_status()


def prepare_models(env):
    (ROOT / "models/embed").mkdir(parents=True, exist_ok=True)
    if not (ROOT / "models/embed/.ready").exists():
        compose("build", "embed-server")
        subprocess.run(["docker", "run", "--rm", "-v", f"{ROOT / 'models/embed'}:/models/embed",
                        "vin-day28-embed-server", "python", "-m", "services.embed_server.download"], check=True)
        (ROOT / "models/embed/.ready").touch()
    if env["LLM_MODE"] == "local":
        compose("up", "-d", "--wait", "local-llm")
        if env["LOCAL_LLM_MODEL"] not in compose("exec", "-T", "local-llm", "ollama", "list", capture=True).split():
            compose("exec", "-T", "local-llm", "ollama", "pull", env["LOCAL_LLM_MODEL"])


def up(env, llm):
    check_docker_memory()
    validate_llm_mode_env(env, llm)
    prepare_models(env)
    prepare_scrape_keys(ROOT, env)
    services = {k: v for f in compose_files(ROOT)
                for k, v in yaml.safe_load((ROOT / f).read_text(encoding="utf8"))["services"].items()}
    config = ROOT / "infra/litellm/config.runtime.yaml"
    rendered = render_litellm_config(env["LLM_MODE"], env, llm, "langfuse-web" in services)
    changed = not config.exists() or config.read_text(encoding="utf8") != rendered
    if changed:
        config.write_text(rendered, encoding="utf8", newline="\n")
    helpers = [k for k, v in services.items() if "build-only" in v.get("profiles", [])]
    if helpers:
        compose("--profile", "build-only", "build", *helpers)
    if env["LLM_MODE"] == "cloud":
        compose("--profile", "local-llm", "stop", "local-llm")
    compose("up", "-d", "--build", "minio-init", "qdrant")
    compose("wait", "minio-init")
    compose("up", "-d", "--build", "--wait", "--wait-timeout", "180", "embed-server", "postgres", "qdrant")
    recreate = ["--force-recreate"] if changed else []
    compose("up", "-d", "--no-deps", "--wait", "--wait-timeout", "300", *recreate, "litellm")
    provision_keys(env)
    if not (ROOT / "data_gen/Dockerfile").is_file():
        compose("up", "-d", "--wait", "--wait-timeout", "180", "connect")
        print("Core only. C1 data_gen/Dockerfile required for the data pipeline.")
        return
    compose("up", "-d", "--build")
    for _ in range(150):
        states = [json.loads(s) for s in compose("ps", "-a", "--format", "json", capture=True).splitlines()]
        pending = [s["Service"] for s in states if s["Service"] in services
                   and not (s["Service"] == "local-llm" and env["LLM_MODE"] == "cloud") and not (
            (s["State"] == "running" and s["Health"] in ("healthy", "") and
             services[s["Service"]].get("restart") != "no") or
            (s["State"] == "exited" and s["ExitCode"] == 0 and services[s["Service"]].get("restart") == "no"))]
        if not pending:
            return
        time.sleep(2)
    raise RuntimeError(f"Services not ready: {pending}")


def main(args):
    if not args:
        sys.exit("init-env | models | up | verify | test | switch | status | stop | lock")
    cmd, *rest = args
    lane = os.getenv("VIN_LANE")
    if cmd == "lock":
        if not lane or rest not in (["acquire"], ["release"]):
            sys.exit("Set VIN_LANE before lock acquire|release")
        return {"acquire": stack_lock.acquire, "release": stack_lock.release}[rest[0]](lane)
    if cmd == "init-env":
        init_env(ROOT)
        return
    stack_lock.require_holder(lane)
    if cmd in ("verify", "test"):
        module = "tests.verify_checkpoints" if cmd == "verify" else "tests.acceptance_runner"
        sys.exit(subprocess.call([sys.executable, "-m", module, *rest], cwd=ROOT))
    if cmd in ("status", "stop"):
        return compose("ps" if cmd == "status" else "stop")
    if cmd not in ("models", "up", "switch"):
        sys.exit("Unknown command")
    env = init_env(ROOT)
    if cmd == "models":
        return prepare_models(env)
    llm = dotenv_values(ROOT / ".llm.env")
    if cmd == "switch":
        if rest not in (["cloud"], ["local"]):
            sys.exit("switch cloud|local")
        env["LLM_MODE"] = rest[0]
        validate_llm_mode_env(env, llm)
        set_key(str(ROOT / ".env"), "LLM_MODE", rest[0], quote_mode="never")
    up(env, llm)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (RuntimeError, subprocess.CalledProcessError, httpx.HTTPError) as exc:
        sys.exit(str(exc))
