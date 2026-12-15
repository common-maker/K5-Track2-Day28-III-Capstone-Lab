from prometheus_client import Counter, Gauge, Histogram

day28_agent_chats_total = Counter("day28_agent_chats_total", "agent chats total", ["outcome"])
day28_agent_chat_seconds = Histogram("day28_agent_chat_seconds", "agent chat seconds", [])
day28_agent_tool_denied_total = Counter("day28_agent_tool_denied_total", "agent tool denied total", ["tool","role"])
day28_pipeline_steps_total = Counter("day28_pipeline_steps_total", "pipeline steps total", ["step","outcome"])
day28_pipeline_gold_version = Gauge("day28_pipeline_gold_version", "pipeline gold version", [])
day28_pipeline_published_seconds = Gauge("day28_pipeline_published_seconds", "pipeline published seconds", [])
day28_pipeline_cdc_delay_seconds = Gauge("day28_pipeline_cdc_delay_seconds", "pipeline cdc delay seconds", [])
day28_sandbox_runs_total = Counter("day28_sandbox_runs_total", "sandbox runs total", ["outcome"])
day28_a2a_tasks_total = Counter("day28_a2a_tasks_total", "a2a tasks total", ["outcome"])
