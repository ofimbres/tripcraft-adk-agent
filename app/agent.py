"""Root ADK entrypoint exporting ``root_agent`` and ``app`` for adk web/run/eval."""

from __future__ import annotations

from google.adk.apps.app import App

from app.observability import configure_telemetry
from app.sub_agents import build_tripcraft_workflow

configure_telemetry()

root_agent = build_tripcraft_workflow()

app = App(
    name="tripcraft",
    root_agent=root_agent,
)
