import yaml
from .mcp_servers import render_mcp_servers


def render_litellm_config(mode, env, llm_env, with_langfuse=False):
    if mode == "local":
        model = dict(model="ollama_chat/" + env["LOCAL_LLM_MODEL"], api_base="http://local-llm:11434")
    elif mode == "cloud":
        model = dict(model=llm_env["LLM_MODEL"], api_key="os.environ/LLM_API_KEY")
    else:
        raise ValueError("Unknown LLM_MODE")
    settings = {"callbacks": ["prometheus"], "turn_off_message_logging": True}
    if with_langfuse:
        settings.update(success_callback=["langfuse"], failure_callback=["langfuse"])
    return yaml.safe_dump(dict(
        model_list=[dict(model_name="llm", litellm_params=model),
                    dict(model_name="embed", litellm_params=dict(model="openai/embed",
                         api_base="http://embed-server:8080/v1", api_key="offline"))],
        mcp_servers=render_mcp_servers(env), litellm_settings=settings,
        general_settings=dict(master_key="os.environ/LITELLM_MASTER_KEY",
                              database_url="os.environ/DATABASE_URL")))
