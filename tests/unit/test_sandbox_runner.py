import hmac
import importlib.util
import sys
import types
from unittest.mock import MagicMock, patch

import prometheus_client
import pytest
import requests
from urllib3.exceptions import ReadTimeoutError
from fastapi.testclient import TestClient


def _find_spec_safe(name: str):
    try:
        return importlib.util.find_spec(name)
    except ModuleNotFoundError:
        return None


def _install_common_stubs_if_missing() -> None:
    if _find_spec_safe("services.common") is None and "services.common" not in sys.modules:
        common_pkg = types.ModuleType("services.common")
        common_pkg.__path__ = []
        sys.modules["services.common"] = common_pkg

    if _find_spec_safe("services.common.auth") is None and "services.common.auth" not in sys.modules:
        auth_mod = types.ModuleType("services.common.auth")

        def verify_bearer_token(auth_header: str | None, expected_token: str) -> None:
            if not auth_header or not expected_token:
                raise PermissionError("missing or invalid bearer token")
            if not hmac.compare_digest(auth_header, f"Bearer {expected_token}"):
                raise PermissionError("invalid bearer token")

        auth_mod.verify_bearer_token = verify_bearer_token
        sys.modules["services.common.auth"] = auth_mod

    if _find_spec_safe("services.common.metrics") is None and "services.common.metrics" not in sys.modules:
        metrics_mod = types.ModuleType("services.common.metrics")
        metrics_mod.day28_sandbox_runs_total = prometheus_client.Counter(
            "day28_sandbox_runs_total",
            "Total sandbox runs",
            ["outcome"],
        )
        sys.modules["services.common.metrics"] = metrics_mod


_install_common_stubs_if_missing()

from services.sandbox_runner.app import app, container_kwargs, pick_runtime  # noqa: E402


def test_container_is_hardened():
    kw = container_kwargs("print(1)", "runc")
    assert kw["image"] == "vin-day28-sandbox-python:1"
    assert kw["command"] == ["python", "-I", "-c", "print(1)"]
    assert kw["network_disabled"] is True and kw["read_only"] is True
    assert kw["cap_drop"] == ["ALL"] and "no-new-privileges:true" in kw["security_opt"]
    assert kw["user"] == "65534:65534" and kw["pids_limit"] == 64
    assert kw["mem_limit"] == kw["memswap_limit"] == "256m"
    assert "noexec" in kw["tmpfs"]["/tmp"] and kw["runtime"] == "runc"
    assert "volumes" not in kw and "network" not in kw


def test_pick_runtime():
    assert pick_runtime({"Runtimes": {"runc": {}, "runsc": {}}}) == "runsc"
    assert pick_runtime({"Runtimes": {"runc": {}}}) == "runc"


def _make_mock_docker_client(
    *,
    stdout: bytes = b"5050\n",
    stderr: bytes = b"",
    status_code: int = 0,
    wait_side_effect=None,
    start_side_effect=None,
    oom_killed: bool = False,
    runtime: str = "runc",
    kernel: str = "6.6.0-test",
    runtimes: dict | None = None,
):
    container = MagicMock()
    container.wait.return_value = {"StatusCode": status_code}
    if wait_side_effect is not None:
        container.wait.side_effect = wait_side_effect
    if start_side_effect is not None:
        container.start.side_effect = start_side_effect

    def _logs(stdout: bool = True, stderr: bool = True):
        if stdout and not stderr:
            return _logs.stdout_bytes
        if stderr and not stdout:
            return _logs.stderr_bytes
        return _logs.stdout_bytes + _logs.stderr_bytes

    _logs.stdout_bytes = stdout
    _logs.stderr_bytes = stderr
    container.logs.side_effect = _logs
    container.attrs = {
        "State": {"OOMKilled": oom_killed},
        "HostConfig": {"Runtime": runtime},
    }

    client = MagicMock()
    client.info.return_value = {
        "KernelVersion": kernel,
        "Runtimes": runtimes if runtimes is not None else {"runc": {}},
    }
    client.containers.create.return_value = container
    return client, container


def test_run_success_returns_stdout_and_exit_code_zero(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    client, container = _make_mock_docker_client(stdout=b"5050\n", stderr=b"", status_code=0)

    with patch("services.sandbox_runner.app.docker.from_env", return_value=client):
        res = TestClient(app).post(
            "/run",
            json={"code": "print(sum(range(1, 101)))"},
            headers={"Authorization": "Bearer secret-token-1234567890123456"},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["stdout"] == "5050\n"
    assert body["stderr"] == ""
    assert body["exit_code"] == 0
    assert body["timed_out"] is False
    assert body["oom_killed"] is False
    assert body["runtime"] == "runc"
    assert isinstance(body["seconds"], float)
    container.start.assert_called_once()
    container.remove.assert_called_once_with(force=True)


@pytest.mark.parametrize("error", [
    requests.exceptions.ReadTimeout("timed out"),
    requests.exceptions.ConnectionError(ReadTimeoutError(None, None, "Read timed out.")),
])
def test_run_timeout_kills_and_returns_137(monkeypatch, error):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    client, container = _make_mock_docker_client(
        wait_side_effect=error,
        stdout=b"",
        stderr=b"",
    )

    with patch("services.sandbox_runner.app.docker.from_env", return_value=client):
        res = TestClient(app).post(
            "/run",
            json={"code": "while True: pass"},
            headers={"Authorization": "Bearer secret-token-1234567890123456"},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["exit_code"] == 137
    assert body["timed_out"] is True
    container.kill.assert_called_once()
    container.remove.assert_called_once_with(force=True)


def test_run_always_removes_container_on_exception(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    client, container = _make_mock_docker_client(
        start_side_effect=RuntimeError("docker start failed"),
    )

    with patch("services.sandbox_runner.app.docker.from_env", return_value=client):
        res = TestClient(app).post(
            "/run",
            json={"code": "print(1)"},
            headers={"Authorization": "Bearer secret-token-1234567890123456"},
        )

    assert res.status_code == 500
    container.remove.assert_called_once_with(force=True)


def test_run_truncates_stdout_4000_and_stderr_2000(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    client, _ = _make_mock_docker_client(
        stdout=b"a" * 5000,
        stderr=b"e" * 3000,
        status_code=1,
    )

    with patch("services.sandbox_runner.app.docker.from_env", return_value=client):
        res = TestClient(app).post(
            "/run",
            json={"code": "print('a'*5000)"},
            headers={"Authorization": "Bearer secret-token-1234567890123456"},
        )

    assert res.status_code == 200
    body = res.json()
    assert len(body["stdout"]) == 4000
    assert len(body["stderr"]) == 2000


@pytest.mark.parametrize("bad_code", ["", "x" * 8001])
def test_run_rejects_invalid_code_length_with_422(monkeypatch, bad_code):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    res = TestClient(app).post(
        "/run",
        json={"code": bad_code},
        headers={"Authorization": "Bearer secret-token-1234567890123456"},
    )
    assert res.status_code == 422


def test_auth_rejects_missing_or_wrong_bearer_token(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    c = TestClient(app)

    assert c.post("/run", json={"code": "print(1)"}).status_code == 401
    assert c.post(
        "/run",
        json={"code": "print(1)"},
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 401
    assert c.get("/probe").status_code == 401
    assert c.get("/probe", headers={"Authorization": "Bearer wrong-token"}).status_code == 401


def test_probe_returns_kernel_and_runtime(monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", "secret-token-1234567890123456")
    client, _ = _make_mock_docker_client(
        kernel="6.8.0-45-generic",
        runtimes={"runc": {}, "runsc": {}},
    )

    with patch("services.sandbox_runner.app.docker.from_env", return_value=client):
        res = TestClient(app).get(
            "/probe",
            headers={"Authorization": "Bearer secret-token-1234567890123456"},
        )

    assert res.status_code == 200
    assert res.json() == {"kernel": "6.8.0-45-generic", "runtime": "runsc"}
