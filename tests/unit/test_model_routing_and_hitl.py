"""Unit tests for strategic model routing and Human-in-the-Loop confirmation gates."""

from __future__ import annotations

import json
from typing import Any

from google.adk.tools import FunctionTool
from google.adk.tools.tool_confirmation import ToolConfirmation

from app.sub_agents import create_sub_agents, resolve_model_routing
from app.tools.planning_tools import book_trip_itinerary, requires_draft_confirmation


class _FakeHitlContext:
    def __init__(self, confirmation: ToolConfirmation | None = None) -> None:
        self.state: dict[str, Any] = {}
        self.tool_confirmation = confirmation
        self.confirmation_requests: list[dict[str, Any]] = []

    def request_confirmation(self, *, hint: str | None = None, payload: Any | None = None) -> None:
        self.confirmation_requests.append({"hint": hint, "payload": payload})


def test_model_routing_defaults_and_env_overrides(monkeypatch: Any) -> None:
    monkeypatch.delenv("GEMINI_FAST_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_REASONING_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    defaults = resolve_model_routing()
    assert defaults.fast_model == "gemini-2.5-flash"
    assert defaults.reasoning_model == "gemini-2.5-pro"

    monkeypatch.setenv("GEMINI_FAST_MODEL", "custom-fast")
    monkeypatch.setenv("GEMINI_REASONING_MODEL", "custom-reasoning")
    agents = create_sub_agents()

    assert agents["intake_router"].model == "custom-fast"
    assert agents["attractions_researcher"].model == "custom-fast"
    assert agents["dining_researcher"].model == "custom-fast"
    assert agents["transit_researcher"].model == "custom-fast"
    assert agents["budget_validator"].model == "custom-fast"
    assert agents["response_presenter"].model == "custom-fast"
    assert agents["itinerary_drafter"].model == "custom-reasoning"


def test_response_presenter_registers_hitl_function_tools() -> None:
    agents = create_sub_agents()
    presenter = agents["response_presenter"]
    tool_map = {t.name: t for t in presenter.tools if isinstance(t, FunctionTool)}
    assert "book_trip_itinerary" in tool_map
    assert "save_itinerary_draft" in tool_map
    assert tool_map["book_trip_itinerary"]._require_confirmation is True
    assert callable(tool_map["save_itinerary_draft"]._require_confirmation)


def test_requires_draft_confirmation_threshold_and_validation() -> None:
    safe_draft = json.dumps({"validation_passed": True, "budget": {"total_usd": 120.0}})
    assert requires_draft_confirmation("ok_trip", safe_draft) is False

    expensive_draft = json.dumps({"validation_passed": True, "budget": {"total_usd": 275.0}})
    assert requires_draft_confirmation("pricey_trip", expensive_draft) is True

    unvalidated_draft = json.dumps({"validation_passed": False, "budget": {"total_usd": 80.0}})
    assert requires_draft_confirmation("risky_trip", unvalidated_draft) is True

    assert requires_draft_confirmation("bad_json", "{not-json") is True


def test_book_trip_itinerary_hitl_lifecycle() -> None:
    # 1. Missing confirmation triggers ADK request_confirmation and pauses.
    pending_ctx = _FakeHitlContext(confirmation=None)
    pending = book_trip_itinerary("trip_01", "port_verbena", 140.0, 2, pending_ctx)  # type: ignore[arg-type]
    assert pending["status"] == "pending_confirmation"
    assert len(pending_ctx.confirmation_requests) == 1
    assert "No real charge" in pending_ctx.confirmation_requests[0]["hint"]

    # 2. Rejected confirmation cancels booking cleanly.
    rejected_ctx = _FakeHitlContext(confirmation=ToolConfirmation(confirmed=False))
    rejected = book_trip_itinerary("trip_01", "port_verbena", 140.0, 2, rejected_ctx)  # type: ignore[arg-type]
    assert rejected["status"] == "error"
    assert rejected["data"]["confirmed"] is False
    assert "latest_booking" not in rejected_ctx.state

    # 3. Approved confirmation produces a simulated confirmation code.
    approved_ctx = _FakeHitlContext(confirmation=ToolConfirmation(confirmed=True))
    approved = book_trip_itinerary("trip_01", "port_verbena", 140.0, 2, approved_ctx)  # type: ignore[arg-type]
    assert approved["status"] == "ok"
    assert approved["data"]["confirmation_code"].startswith("SYNTH-")
    assert approved["data"]["simulated"] is True
    assert approved_ctx.state["latest_booking"] == approved["data"]
