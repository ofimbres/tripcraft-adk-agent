"""Integration tests verifying the ADK 2.x workflow graph, loop gate, and FastAPI endpoints."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from google.adk.workflow import Workflow

from app.agent import app as adk_app
from app.agent import root_agent
from app.server import create_app
from app.sub_agents.agents import (
    MAX_REFINEMENT_ITERATIONS,
    _parse_validation_passed,
    route_after_validation,
)


def test_workflow_graph_structure_and_adk_app_export() -> None:
    assert isinstance(root_agent, Workflow)
    assert root_agent.name == "tripcraft_workflow"
    assert adk_app.root_agent is root_agent
    assert root_agent.graph is not None
    assert len(root_agent.graph.nodes) == 10
    assert len(root_agent.graph.edges) == 12


def test_validator_gate_routes_and_bounds_loop() -> None:
    # Failing report loops back up to MAX_REFINEMENT_ITERATIONS, then exits safely.
    state: dict[str, Any] = {"validation_report": '{"passed": false}', "loop_iteration": 0}
    assert route_after_validation(state) == "refine"
    assert state["loop_iteration"] == 1

    assert route_after_validation(state) == "refine"
    assert state["loop_iteration"] == MAX_REFINEMENT_ITERATIONS

    assert route_after_validation(state) == "present"

    # Passing report exits immediately.
    pass_state: dict[str, Any] = {
        "validation_report": '{"status": "ok", "data": {"passed": true}}',
        "loop_iteration": 0,
    }
    assert route_after_validation(pass_state) == "present"


def test_parse_validation_passed_handles_fenced_json() -> None:
    fenced = '```json\n{"status": "ok", "data": {"passed": true}}\n```'
    assert _parse_validation_passed(fenced) is True
    assert _parse_validation_passed('{"status": "ok", "data": {"passed": false}}') is False


def test_fastapi_health_ready_card_metrics_and_no_creds_guard(monkeypatch: Any) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "0")
    monkeypatch.setenv("OTEL_EXPORTER", "none")

    client = TestClient(create_app())

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["cities_loaded"] == 3

    card = client.get("/.well-known/agent.json")
    assert card.status_code == 200
    assert card.json()["name"] == "tripcraft-adk-agent"
    assert len(card.json()["skills"]) == 2

    metrics = client.get("/metrics/summary")
    assert metrics.status_code == 200
    assert "counters" in metrics.json()

    plan = client.post("/api/v1/plan", json={"prompt": "Plan a weekend in Port Verbena"})
    assert plan.status_code == 503
    assert "GEMINI_API_KEY" in plan.json()["detail"]
