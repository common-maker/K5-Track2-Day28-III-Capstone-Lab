from pathlib import Path
import yaml
from infra.litellm.render_config import render_litellm_config

ROOT = Path(__file__).resolve().parents[2]


def test_render_litellm_langfuse_and_mcp_blocks():
    for enabled in (False, True):
        cfg = yaml.safe_load(render_litellm_config("local", {"LOCAL_LLM_MODEL": "qwen2.5:3b"}, {}, enabled))
        assert set(cfg["mcp_servers"]) == {"mcp_data", "mcp_knowledge", "mcp_actions"}
        assert ("success_callback" in cfg["litellm_settings"]) == enabled


def test_render_litellm_cloud_vs_local():
    env = {"LOCAL_LLM_MODEL": "qwen2.5:3b"}
    cloud = yaml.safe_load(render_litellm_config("cloud", env, {"LLM_MODEL": "openai/gpt-4o-mini", "LLM_API_KEY": "sk-1"}))
    m = {x["model_name"]: x["litellm_params"] for x in cloud["model_list"]}
    assert m["llm"]["model"] == "openai/gpt-4o-mini"
    assert m["llm"]["api_key"] == "os.environ/LLM_API_KEY"
    assert m["embed"]["api_base"] == "http://embed-server:8080/v1"
    assert "sk-1" not in render_litellm_config("cloud", env, {"LLM_MODEL": "x", "LLM_API_KEY": "sk-1"})

    local = yaml.safe_load(render_litellm_config("local", env, {}))
    lm = {x["model_name"]: x["litellm_params"] for x in local["model_list"]}
    assert lm["llm"]["model"] == "ollama_chat/qwen2.5:3b"
    assert lm["llm"]["api_base"] == "http://local-llm:11434"


def test_postgres_init_has_databases_roles_and_publication():
    sql = (ROOT / "infra/postgres/00-init.sh").read_text(encoding="utf-8") + (ROOT / "infra/postgres/init.sql").read_text(encoding="utf-8")
    for token in ["capstone", "airflow", "litellm", "langfuse", "agent", "day28_publication",
                  "agent_app", "agent_state", "cdc", "ingest", "serving.account_features", "vector"]:
        assert token in sql
