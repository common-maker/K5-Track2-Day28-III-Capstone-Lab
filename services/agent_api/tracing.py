"""Langfuse + W3C traceparent tracing helpers for agent-api."""

from __future__ import annotations

import os
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator
from urllib.parse import urlparse

import httpx

_current_traceparent: ContextVar[str | None] = ContextVar("agent_traceparent", default=None)
_current_langfuse: ContextVar[Any] = ContextVar("agent_langfuse", default=None)


def generate_traceparent() -> str:
    """Generate a valid W3C traceparent header value."""
    trace_id = uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]
    return f"00-{trace_id}-{span_id}-01"


def get_current_traceparent() -> str | None:
    """Return the active traceparent header for the current async context, if any."""
    return _current_traceparent.get()


def _langfuse_config() -> tuple[str, str, str] | None:
    host = (os.environ.get("LANGFUSE_HOST") or os.environ.get("LANGFUSE_BASE_URL") or "").strip()
    pub = (
        os.environ.get("LANGFUSE_PUBLIC_KEY")
        or os.environ.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY")
        or ""
    ).strip()
    sec = (
        os.environ.get("LANGFUSE_SECRET_KEY")
        or os.environ.get("LANGFUSE_INIT_PROJECT_SECRET_KEY")
        or ""
    ).strip()
    if not (host and pub and sec):
        return None
    parsed = urlparse(host)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return host.rstrip("/"), pub, sec


def _is_host_reachable(host: str) -> bool:
    try:
        with httpx.Client(timeout=1.5) as client:
            client.get(f"{host}/api/public/health")
        return True
    except Exception:
        return False


@contextmanager
def start_chat_trace(session_id: str) -> Iterator[None]:
    """Context manager for a root 'agent-chat' trace with session_id; no-op when unconfigured/unreachable."""
    tp = generate_traceparent()
    tp_token = _current_traceparent.set(tp)
    cfg = _langfuse_config()
    if cfg is None:
        try:
            yield
        finally:
            _current_traceparent.reset(tp_token)
        return

    host, pub, sec = cfg
    if not _is_host_reachable(host):
        try:
            yield
        finally:
            _current_traceparent.reset(tp_token)
        return

    client = None
    lf_token = None
    entered = False
    try:
        from langfuse import Langfuse, propagate_attributes

        client = Langfuse(public_key=pub, secret_key=sec, host=host)
        lf_token = _current_langfuse.set(client)
        with client.start_as_current_observation(name="agent-chat", as_type="span"):
            with propagate_attributes(session_id=session_id, trace_name="agent-chat"):
                entered = True
                yield
    except Exception:
        if entered:
            raise
        # Never fail a chat request due to observability errors
        yield
    finally:
        if lf_token is not None:
            _current_langfuse.reset(lf_token)
        if client is not None:
            try:
                client.flush()
            except Exception:
                pass
        _current_traceparent.reset(tp_token)


@contextmanager
def start_span(name: str, input_data: Any = None) -> Iterator[None]:
    """Optional child span inside an active Langfuse trace; always safe no-op otherwise."""
    client = _current_langfuse.get()
    if client is None:
        yield
        return
    entered = False
    try:
        with client.start_as_current_observation(name=name, as_type="span", input=input_data):
            entered = True
            yield
    except Exception:
        if entered:
            raise
        yield
