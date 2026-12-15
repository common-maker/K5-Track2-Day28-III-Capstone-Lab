"""LiteLLM MCP server registry helper."""

from __future__ import annotations


def render_mcp_servers(env: dict[str, str]) -> dict[str, dict[str, str]]:
    """Return LiteLLM mcp_servers config pointing to the three internal MCP servers."""
    _ = env
    return {
        "mcp_data": {"url": "http://mcp-data:8000/mcp", "transport": "http"},
        "mcp_knowledge": {"url": "http://mcp-knowledge:8000/mcp", "transport": "http"},
        "mcp_actions": {"url": "http://mcp-actions:8000/mcp", "transport": "http"},
    }
