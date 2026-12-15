from pathlib import Path
import pytest
from scripts.cli import REQUIRED_SECRETS, init_env, validate_llm_mode_env

def test_init_env_generates_all_secrets_and_is_stable(tmp_path: Path):
    env1 = init_env(tmp_path, mode="local")
    for name in REQUIRED_SECRETS:
        assert len(env1[name]) >= 24, name
    for name in ["REDIS_PASSWORD", "CLICKHOUSE_PASSWORD", "LANGFUSE_NEXTAUTH_SECRET", "LANGFUSE_SALT",
                 "LANGFUSE_ENCRYPTION_KEY", "LANGFUSE_INIT_PROJECT_SECRET_KEY", "LANGFUSE_INIT_USER_PASSWORD"]:
        assert name in REQUIRED_SECRETS
    assert len(env1["LANGFUSE_ENCRYPTION_KEY"]) == 64  # 32-byte hex, required by Langfuse
    assert init_env(tmp_path, mode="local")["JWT_SECRET"] == env1["JWT_SECRET"]


def test_validate_llm_mode_env(tmp_path: Path):
    env = init_env(tmp_path, mode="local")
    validate_llm_mode_env(env, {})
    cloud_env = {**env, "LLM_MODE": "cloud"}
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        validate_llm_mode_env(cloud_env, {})
    validate_llm_mode_env(cloud_env, {"LLM_API_KEY": "sk-test-123", "LLM_MODEL": "openai/gpt-4o-mini"})


def test_repo_files_use_lf_endings():
    root = Path(__file__).resolve().parents[2]
    for pattern in [".gitattributes", "Makefile", "scripts/*.py", "compose.yaml", "compose.gpu.yaml", "compose/*.yaml",
                    "infra/**/*.sh", "infra/**/*.sql", "*/Dockerfile", "services/*/Dockerfile", "infra/*/Dockerfile"]:
        for path in root.glob(pattern):
            assert b"\r\n" not in path.read_bytes(), f"{path} contains CRLF"


def test_docker_commands_refuse_other_lane(monkeypatch):
    from scripts import cli, stack_lock
    monkeypatch.setenv("VIN_LANE", "lane-b")
    monkeypatch.setattr(stack_lock, "holder", lambda path=None: "lane-a")
    for cmd in ("models", "up", "switch", "verify", "test", "status", "stop"):
        with pytest.raises(RuntimeError, match="lane-a"):
            cli.main([cmd])


def test_use_local_llm_gpu_modes(monkeypatch):
    from scripts import cli

    monkeypatch.delenv("LOCAL_LLM_GPU", raising=False)
    for val in ("cpu", "0", "false", "no", "off"):
        assert cli.use_local_llm_gpu({"LOCAL_LLM_GPU": val}) is False
    for val in ("gpu", "1", "true", "yes", "on", "nvidia"):
        assert cli.use_local_llm_gpu({"LOCAL_LLM_GPU": val}) is True

    monkeypatch.setattr(cli, "has_nvidia_gpu", lambda: True)
    assert cli.use_local_llm_gpu({"LOCAL_LLM_GPU": "auto"}) is True
    assert cli.use_local_llm_gpu({}) is True

    monkeypatch.setenv("LOCAL_LLM_GPU", "cpu")
    assert cli.use_local_llm_gpu({"LOCAL_LLM_GPU": "gpu"}) is False

    monkeypatch.setenv("LOCAL_LLM_GPU", "invalid-mode")
    with pytest.raises(RuntimeError, match="LOCAL_LLM_GPU"):
        cli.use_local_llm_gpu({})


def test_switch_cloud_rejects_missing_key_before_mutating_env(tmp_path, monkeypatch):
    from dotenv import dotenv_values
    from scripts import cli

    init_env(tmp_path, mode="local")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.delenv("VIN_LANE", raising=False)
    monkeypatch.setattr(cli, "up", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("up should not run")))

    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        cli.main(["switch", "cloud"])
    assert dotenv_values(tmp_path / ".env")["LLM_MODE"] == "local"
