from pathlib import Path
from tests.unit.compose_util import load_merged_compose, plane_of

ROOT = Path(__file__).resolve().parents[2]


def test_compose_depends_on_stays_in_plane():
    merged = load_merged_compose(ROOT)
    for name, svc in merged["services"].items():
        deps = svc.get("depends_on", {})
        for dep in (deps if isinstance(deps, (list, dict)) else []):
            assert plane_of(dep, ROOT) in {plane_of(name, ROOT), "root"}, f"{name} -> {dep}"


def test_compose_binds_localhost_and_limits_memory():  # moved here from base Task 2
    merged = load_merged_compose(ROOT)
    assert merged["name"] == "vin-day28"
    for name, svc in merged["services"].items():
        assert all(str(p).startswith("127.0.0.1:") for p in svc.get("ports", [])), name
        if svc.get("restart") != "no" and "build-only" not in svc.get("profiles", []):
            assert "mem_limit" in svc, name


def test_gpu_override_targets_only_local_llm_and_base_is_cpu_safe():
    import yaml

    base = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf8"))
    base_llm = base["services"]["local-llm"]
    reservations = base_llm.get("deploy", {}).get("resources", {}).get("reservations", {})
    assert "devices" not in reservations
    env = base_llm.get("environment", {})
    for var in ("OLLAMA_NUM_PARALLEL", "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_CONTEXT_LENGTH"):
        assert var in env

    gpu = yaml.safe_load((ROOT / "compose.gpu.yaml").read_text(encoding="utf8"))
    assert set(gpu["services"]) == {"local-llm"}
    devices = gpu["services"]["local-llm"]["deploy"]["resources"]["reservations"]["devices"]
    assert any(d.get("driver") == "nvidia" and "gpu" in d.get("capabilities", []) for d in devices)
