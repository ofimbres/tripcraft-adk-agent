"""Session storage, long-term memory factories, and bounded context compaction helpers."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from google.adk.memory import BaseMemoryService, InMemoryMemoryService
from google.adk.sessions import BaseSessionService, InMemorySessionService


def get_session_service_uri() -> str | None:
    """Return the configured persistent session DB URI, or None for in-memory mode."""
    backend = os.getenv("SESSION_BACKEND", "in_memory").strip().lower()
    if backend in {"", "in_memory", "memory"}:
        return None
    db_url = os.getenv("SESSION_DB_URL", "").strip()
    if not db_url:
        raise ValueError("SESSION_DB_URL must be set when SESSION_BACKEND is not 'in_memory'.")
    return db_url


def create_session_service() -> BaseSessionService:
    """Create the configured ADK SessionService (in-memory by default, SQL DB optional)."""
    db_url = get_session_service_uri()
    if db_url is None:
        return InMemorySessionService()

    from google.adk.sessions.database_session_service import DatabaseSessionService

    return DatabaseSessionService(db_url=db_url)


def create_memory_service() -> BaseMemoryService:
    """Create the configured ADK MemoryService (in-memory by default, Vertex optional)."""
    backend = os.getenv("MEMORY_BACKEND", "in_memory").strip().lower()
    if backend in {"", "in_memory", "memory"}:
        return InMemoryMemoryService()

    if backend == "vertex":
        project = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1").strip()
        engine_id = os.getenv("VERTEX_AGENT_ENGINE_ID", "").strip()
        if not project or not engine_id:
            raise ValueError(
                "GOOGLE_CLOUD_PROJECT and VERTEX_AGENT_ENGINE_ID are required when "
                "MEMORY_BACKEND='vertex'."
            )
        from google.adk.memory.vertex_ai_memory_bank_service import (
            VertexAiMemoryBankService,
        )

        return VertexAiMemoryBankService(
            project=project,
            location=location,
            agent_engine_id=engine_id,
        )

    raise ValueError(f"Unsupported MEMORY_BACKEND '{backend}'. Use 'in_memory' or 'vertex'.")


def build_bounded_context(state: Mapping[str, Any], max_chars: int = 1200) -> str:
    """Compact key session state fields into a bounded prompt snippet.

    Prevents unbounded context growth across multi-turn planning and retry loops.
    """
    sections: list[str] = []

    prefs = state.get("user:preferences")
    if prefs:
        sections.append(f"Traveler preferences: {json.dumps(prefs, sort_keys=True)}")

    for label, key in [
        ("Trip intake", "trip_intake"),
        ("Latest validation", "validation_report"),
        ("Iteration count", "loop_iteration"),
    ]:
        val = state.get(key)
        if val is not None and val != "":
            serialized = val if isinstance(val, str) else json.dumps(val, sort_keys=True)
            sections.append(f"{label}: {serialized}")

    combined = "\n".join(sections)
    if len(combined) <= max_chars:
        return combined
    return combined[: max_chars - 16].rstrip() + "\n...[truncated]"
