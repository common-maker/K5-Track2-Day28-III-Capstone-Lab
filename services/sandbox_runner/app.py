import os
import platform
import time
from typing import Any

import docker
import requests
from urllib3.exceptions import ReadTimeoutError
from fastapi import FastAPI, Header, HTTPException, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from services.common.auth import verify_bearer_token
from services.common.metrics import day28_sandbox_runs_total

SANDBOX_IMAGE = "vin-day28-sandbox-python:1"
SANDBOX_TIMEOUT_SECONDS = 10
STDOUT_LIMIT = 4000
STDERR_LIMIT = 2000

app = FastAPI(title="sandbox-runner")


class RunRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=8000)


def pick_runtime(docker_info: dict[str, Any]) -> str:
    """Return 'runsc' when available in Docker runtimes, otherwise 'runc'."""
    runtimes = docker_info.get("Runtimes") or {}
    return "runsc" if "runsc" in runtimes else "runc"


def container_kwargs(code: str, runtime: str) -> dict[str, Any]:
    """Build hardened container creation kwargs for ephemeral Python execution."""
    return {
        "image": SANDBOX_IMAGE,
        "command": ["python", "-I", "-c", code],
        "network_disabled": True,
        "read_only": True,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "user": "65534:65534",
        "pids_limit": 64,
        "mem_limit": "256m",
        "memswap_limit": "256m",
        "nano_cpus": 500_000_000,
        "tmpfs": {"/tmp": "rw,noexec,nosuid,size=64m"},
        "runtime": runtime,
    }


def _require_auth(authorization: str | None) -> None:
    expected = os.environ.get("SANDBOX_TOKEN", "")
    try:
        verify_bearer_token(authorization, expected)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail="Unauthorized") from exc


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/probe")
def probe(authorization: str | None = Header(default=None)) -> dict[str, str]:
    _require_auth(authorization)
    client = docker.from_env()
    info = client.info()
    runtime = pick_runtime(info)
    kernel = info.get("KernelVersion") or platform.release()
    return {"kernel": kernel, "runtime": runtime}


@app.post("/run")
def run_code(
    req: RunRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_auth(authorization)
    client = docker.from_env()
    runtime = pick_runtime(client.info())
    container = client.containers.create(**container_kwargs(req.code, runtime))

    timed_out = False
    exit_code = 1
    stdout = ""
    stderr = ""
    oom_killed = False
    actual_runtime = runtime
    t0 = time.monotonic()

    try:
        container.start()
        try:
            wait_result = container.wait(timeout=SANDBOX_TIMEOUT_SECONDS)
            exit_code = int(wait_result.get("StatusCode", 0))
        except (TimeoutError, requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            # Docker SDK can wrap urllib3 read timeouts in ConnectionError on a Unix socket.
            if (isinstance(exc, requests.exceptions.ConnectionError)
                    and not isinstance(exc, requests.exceptions.Timeout)
                    and not any(isinstance(arg, ReadTimeoutError) for arg in exc.args)):
                raise
            timed_out = True
            exit_code = 137
            try:
                container.kill()
            except Exception:
                pass

        raw_stdout = container.logs(stdout=True, stderr=False)
        raw_stderr = container.logs(stdout=False, stderr=True)
        stdout = raw_stdout.decode("utf-8", errors="replace")[:STDOUT_LIMIT]
        stderr = raw_stderr.decode("utf-8", errors="replace")[:STDERR_LIMIT]

        container.reload()
        attrs = container.attrs or {}
        oom_killed = bool(attrs.get("State", {}).get("OOMKilled", False))
        actual_runtime = attrs.get("HostConfig", {}).get("Runtime") or runtime

        if timed_out:
            outcome = "timeout"
        elif exit_code == 0:
            outcome = "ok"
        else:
            outcome = "error"
        day28_sandbox_runs_total.labels(outcome=outcome).inc()
    except Exception as exc:
        day28_sandbox_runs_total.labels(outcome="error").inc()
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        container.remove(force=True)

    seconds = round(time.monotonic() - t0, 4)
    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "stdout": stdout,
        "stderr": stderr,
        "oom_killed": oom_killed,
        "runtime": actual_runtime,
        "seconds": seconds,
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8090)
