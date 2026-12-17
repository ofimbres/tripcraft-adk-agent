"""Unit tests for session/memory factories and bounded context compaction."""

from __future__ import annotations

import pytest
from google.adk.memory import InMemoryMemoryService
from google.adk.sessions import InMemorySessionService

from app.memory import build_bounded_context, create_memory_service, create_session_service


def test_default_factories_return_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SESSION_BACKEND", "in_memory")
    monkeypatch.setenv("MEMORY_BACKEND", "in_memory")
    assert isinstance(create_session_service(), InMemorySessionService)
    assert isinstance(create_memory_service(), InMemoryMemoryService)


def test_vertex_memory_requires_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_BACKEND", "vertex")
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("VERTEX_AGENT_ENGINE_ID", raising=False)
    with pytest.raises(ValueError, match="GOOGLE_CLOUD_PROJECT"):
        create_memory_service()


def test_invalid_memory_backend_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_BACKEND", "unsupported")
    with pytest.raises(ValueError, match="Unsupported MEMORY_BACKEND"):
        create_memory_service()


def test_build_bounded_context_truncates_cleanly() -> None:
    state = {
        "user:preferences": {"dietary_restrictions": ["vegan"], "pace": "relaxed"},
        "trip_intake": "x" * 2000,
        "loop_iteration": 1,
    }
    compact = build_bounded_context(state, max_chars=240)
    assert len(compact) <= 240
    assert compact.endswith("...[truncated]")
