"""FastAPI server wrapping TripCraft with health checks, metrics, and an A2A agent card."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from google.adk.runners import Runner
from google.genai import types
from pydantic import BaseModel, Field

from app import __version__
from app.agent import app as adk_app
from app.memory import create_memory_service, create_session_service
from app.observability import configure_telemetry, get_logger, get_tracer, metrics_registry
from app.tools.catalog_tools import search_cities

load_dotenv()
logger = get_logger("tripcraft.server")
tracer = get_tracer("tripcraft.server")


class PlanRequest(BaseModel):
    """Input payload for ``POST /api/v1/plan``."""

    prompt: str = Field(min_length=3, max_length=4000)
    user_id: str = Field(default="demo_user", min_length=1, max_length=64)
    session_id: str | None = Field(default=None, max_length=64)


class PlanResponse(BaseModel):
    """Output payload returned by ``POST /api/v1/plan``."""

    session_id: str
    trace_id: str | None
    response_text: str
    latency_ms: float


def _build_agent_card() -> dict[str, Any]:
    return {
        "name": "tripcraft-adk-agent",
        "version": __version__,
        "description": (
            "Strictly synthetic multi-agent weekend trip and budget planner built with Google ADK."
        ),
        "protocol": "a2a-inspired-v1",
        "capabilities": {
            "streaming": False,
            "memory": True,
            "structured_output": True,
            "guardrails": True,
            "model_routing": True,
            "human_in_the_loop": True,
        },
        "skills": [
            {
                "id": "plan_weekend_trip",
                "name": "Plan Synthetic Weekend Trip",
                "description": (
                    "Researches fictional attractions, dining, and transit in parallel, "
                    "drafts an itinerary, and validates budget, pace, diet, and accessibility."
                ),
            },
            {
                "id": "manage_preferences",
                "name": "Save & Recall Traveler Preferences",
                "description": "Persists dietary, pace, budget, and accessibility preferences.",
            },
        ],
        "endpoints": {
            "plan": "/api/v1/plan",
            "health": "/healthz",
            "ready": "/readyz",
            "metrics": "/metrics/summary",
        },
    }


def create_app() -> FastAPI:
    """Create the FastAPI application with lifespan-managed telemetry and ADK services."""
    session_service = create_session_service()
    memory_service = create_memory_service()
    runner = Runner(
        app=adk_app,
        session_service=session_service,
        memory_service=memory_service,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        configure_telemetry()
        logger.info("TripCraft server started", extra={"structured": {"event": "startup"}})
        yield
        logger.info("TripCraft server shutting down", extra={"structured": {"event": "shutdown"}})

    api = FastAPI(
        title="TripCraft ADK Agent",
        version=__version__,
        description="Synthetic multi-agent weekend trip and budget planner.",
        lifespan=lifespan,
    )

    allowed_origins = [
        o.strip()
        for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:8080").split(
            ","
        )
        if o.strip()
    ]
    api.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @api.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "tripcraft-adk-agent", "version": __version__}

    @api.get("/readyz")
    async def readyz() -> dict[str, Any]:
        catalog_check = search_cities()
        if catalog_check["status"] != "ok":
            raise HTTPException(status_code=503, detail="Synthetic catalog unavailable.")
        return {
            "status": "ready",
            "cities_loaded": catalog_check["data"]["count"],
            "session_backend": os.getenv("SESSION_BACKEND", "in_memory"),
            "memory_backend": os.getenv("MEMORY_BACKEND", "in_memory"),
        }

    @api.get("/metrics/summary")
    async def metrics_summary() -> dict[str, Any]:
        return metrics_registry.snapshot()

    @api.get("/.well-known/agent.json")
    async def agent_card() -> dict[str, Any]:
        return _build_agent_card()

    @api.post("/api/v1/plan", response_model=PlanResponse)
    async def plan_trip(request: PlanRequest) -> PlanResponse:
        has_api_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
        use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "0").strip() == "1"
        if not has_api_key and not use_vertex:
            raise HTTPException(
                status_code=503,
                detail=(
                    "No model credentials configured. Set GEMINI_API_KEY (or "
                    "GOOGLE_GENAI_USE_VERTEXAI=1) to execute live LLM calls."
                ),
            )

        session_id = request.session_id or f"sess_{uuid.uuid4().hex[:12]}"
        metrics_registry.inc("requests_total")
        start = time.perf_counter()

        existing = await session_service.get_session(
            app_name="tripcraft",
            user_id=request.user_id,
            session_id=session_id,
        )
        if existing is None:
            await session_service.create_session(
                app_name="tripcraft",
                user_id=request.user_id,
                session_id=session_id,
            )

        with tracer.start_as_current_span("tripcraft.api.plan") as span:
            span_ctx = span.get_span_context()
            trace_id = format(span_ctx.trace_id, "032x") if span_ctx.is_valid else None
            span.set_attribute("tripcraft.session_id", session_id)

            chunks: list[str] = []
            message = types.Content(
                role="user",
                parts=[types.Part.from_text(text=request.prompt)],
            )
            async for event in runner.run_async(
                user_id=request.user_id,
                session_id=session_id,
                new_message=message,
            ):
                content = getattr(event, "content", None)
                parts = getattr(content, "parts", None) or []
                for part in parts:
                    text = getattr(part, "text", None)
                    if text and event.is_final_response():
                        chunks.append(text)

            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            metrics_registry.observe_latency("api:plan", latency_ms)

            logger.info(
                "Completed /api/v1/plan request",
                extra={
                    "structured": {
                        "event": "api_plan_complete",
                        "session_id": session_id,
                        "latency_ms": latency_ms,
                    }
                },
            )
            return PlanResponse(
                session_id=session_id,
                trace_id=trace_id,
                response_text="\n".join(chunks) or "No response text produced.",
                latency_ms=latency_ms,
            )

    return api


app = create_app()
