"""Sub-agent definitions and graph builder using ADK 2.x Workflow orchestration."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol

from google.adk.agents import LlmAgent
from google.adk.agents.context import Context
from google.adk.tools import FunctionTool
from google.adk.workflow import START, JoinNode, RetryConfig, Workflow, node

from app.callbacks import (
    after_model_telemetry,
    after_tool_telemetry,
    before_model_guardrail,
    before_tool_guardrail,
)
from app.observability import get_logger, metrics_registry
from app.schemas import TripItinerary
from app.tools import (
    book_trip_itinerary,
    calculate_trip_budget,
    estimate_transit,
    recall_trip_preferences,
    requires_draft_confirmation,
    save_itinerary_draft,
    save_trip_preference,
    search_attractions,
    search_cities,
    search_restaurants,
    validate_itinerary_constraints,
)

logger = get_logger("tripcraft.workflow")
MAX_REFINEMENT_ITERATIONS = 2
DEFAULT_FAST_MODEL = os.getenv("GEMINI_FAST_MODEL", os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
DEFAULT_REASONING_MODEL = os.getenv("GEMINI_REASONING_MODEL", "gemini-2.5-pro")


@dataclass(frozen=True)
class ModelRoutingConfig:
    """Strategic two-tier model assignment balancing latency/cost vs. reasoning depth.

    - ``fast_model``: intent intake, parallel catalog lookups, validation tool calls,
      and final response formatting.
    - ``reasoning_model``: multi-constraint itinerary synthesis and iterative refinement.
    """

    fast_model: str
    reasoning_model: str


def resolve_model_routing(
    model: str | None = None,
    fast_model: str | None = None,
    reasoning_model: str | None = None,
) -> ModelRoutingConfig:
    """Resolve model tiers from explicit overrides or environment variables."""
    if model is not None:
        return ModelRoutingConfig(
            fast_model=fast_model or model,
            reasoning_model=reasoning_model or model,
        )
    env_fast = os.getenv("GEMINI_FAST_MODEL") or os.getenv("GEMINI_MODEL") or DEFAULT_FAST_MODEL
    env_reasoning = os.getenv("GEMINI_REASONING_MODEL") or DEFAULT_REASONING_MODEL
    return ModelRoutingConfig(
        fast_model=fast_model or env_fast,
        reasoning_model=reasoning_model or env_reasoning,
    )


def _parse_validation_passed(raw: Any) -> bool:
    if isinstance(raw, dict):
        if "passed" in raw:
            return bool(raw["passed"])
        data = raw.get("data")
        if isinstance(data, dict) and "passed" in data:
            return bool(data["passed"])
    if isinstance(raw, str):
        stripped = raw.strip()
        if "```" in stripped:
            parts = stripped.split("```")
            for part in parts:
                candidate = part.removeprefix("json").strip()
                if candidate.startswith("{"):
                    stripped = candidate
                    break
        try:
            parsed = json.loads(stripped)
            return _parse_validation_passed(parsed)
        except json.JSONDecodeError:
            lowered = stripped.lower()
            if '"passed": true' in lowered or "validation passed" in lowered:
                return True
    return False


class _StateLike(Protocol):
    def get(self, key: str, default: Any = None) -> Any: ...
    def __setitem__(self, key: str, value: Any) -> None: ...


def route_after_validation(state: _StateLike) -> str:
    """Decide whether to refine the draft or proceed to final presentation."""
    iteration = int(state.get("loop_iteration", 0))
    passed = _parse_validation_passed(state.get("validation_report"))
    if passed:
        logger.info(
            "Validation passed",
            extra={
                "structured": {
                    "event": "validator_gate",
                    "route": "present",
                    "iteration": iteration,
                }
            },
        )
        return "present"

    if iteration < MAX_REFINEMENT_ITERATIONS:
        next_iteration = iteration + 1
        state["loop_iteration"] = next_iteration
        metrics_registry.inc("loop_iterations")
        logger.info(
            "Validation failed; scheduling refinement iteration",
            extra={
                "structured": {
                    "event": "validator_gate",
                    "route": "refine",
                    "iteration": next_iteration,
                }
            },
        )
        return "refine"

    logger.warning(
        "Max refinement iterations reached; presenting best available plan",
        extra={
            "structured": {"event": "validator_gate", "route": "present", "iteration": iteration}
        },
    )
    return "present"


@node(name="validator_gate")
def validator_gate(ctx: Context) -> str:
    """ADK workflow node wrapping ``route_after_validation``."""
    return route_after_validation(ctx.state)


def create_sub_agents(
    model: str | None = None,
    fast_model: str | None = None,
    reasoning_model: str | None = None,
) -> dict[str, LlmAgent]:
    """Instantiate TripCraft LlmAgent nodes with strategic model routing and HITL tools."""
    routing = resolve_model_routing(
        model=model,
        fast_model=fast_model,
        reasoning_model=reasoning_model,
    )
    retry = RetryConfig(max_attempts=2)

    save_draft_tool = FunctionTool(
        save_itinerary_draft,
        require_confirmation=requires_draft_confirmation,
    )
    book_trip_tool = FunctionTool(
        book_trip_itinerary,
        require_confirmation=True,
    )

    intake_router = LlmAgent(
        name="intake_router",
        model=routing.fast_model,
        description="Recalls traveler preferences, saves new preferences, and extracts trip constraints.",
        instruction=(
            "You are TripCraft's intake coordinator working strictly over a synthetic catalog "
            "(Port Verbena, Pinecrest, Cinderford).\n"
            "1. Call recall_trip_preferences first to load any saved traveler preferences.\n"
            "2. If the user explicitly states a new preference (dietary restriction, pace, budget cap, "
            "accessibility need, or interest), call save_trip_preference.\n"
            "3. If the city is unspecified, call search_cities to pick the best matching city.\n"
            "4. Summarize normalized trip constraints as JSON with keys: city_id, days (default 2), "
            "budget_cap_usd (default 150), pace, dietary_restrictions, wheelchair_accessible_only, interests."
        ),
        tools=[recall_trip_preferences, save_trip_preference, search_cities],
        output_key="trip_intake",
        retry_config=retry,
        before_model_callback=before_model_guardrail,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    attractions_researcher = LlmAgent(
        name="attractions_researcher",
        model=routing.fast_model,
        description="Researches synthetic attractions matching interests, budget, and accessibility.",
        instruction=(
            "Using trip_intake from state ({trip_intake}), call search_attractions for the chosen "
            "city_id. Honor wheelchair_accessible_only when true. Return a concise JSON list of top options."
        ),
        tools=[search_attractions],
        output_key="attractions_research",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    dining_researcher = LlmAgent(
        name="dining_researcher",
        model=routing.fast_model,
        description="Researches synthetic restaurants honoring dietary restrictions and meal slots.",
        instruction=(
            "Using trip_intake from state ({trip_intake}), call search_restaurants for breakfast, "
            "lunch, and dinner in the chosen city_id, filtering by any dietary_restrictions. "
            "Return a concise JSON summary grouped by meal slot."
        ),
        tools=[search_restaurants],
        output_key="dining_research",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    transit_researcher = LlmAgent(
        name="transit_researcher",
        model=routing.fast_model,
        description="Estimates local transit passes versus single rides plus airport shuttle cost.",
        instruction=(
            "Using trip_intake from state ({trip_intake}), call estimate_transit for the chosen "
            "city_id and days. Return the exact JSON cost recommendation."
        ),
        tools=[estimate_transit],
        output_key="transit_research",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    itinerary_drafter = LlmAgent(
        name="itinerary_drafter",
        model=routing.reasoning_model,
        description="Synthesizes parallel research into a day-by-day draft and applies validator feedback.",
        instruction=(
            "Draft a cohesive day-by-day itinerary in JSON using only venues returned by the research steps:\n"
            "- Trip intake: {trip_intake}\n"
            "- Attractions: {attractions_research}\n"
            "- Dining: {dining_research}\n"
            "- Transit: {transit_research}\n"
            "- Previous validation feedback (if refining): {validation_report?}\n"
            "Rules:\n"
            "- Avoid duplicate item_id values across days.\n"
            "- Respect dietary_tags, wheelchair_accessible, pace duration cap, and budget_cap_usd.\n"
            "- If validation feedback reports violations, fix every listed violation explicitly."
        ),
        output_key="draft_itinerary",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
    )

    budget_validator = LlmAgent(
        name="budget_validator",
        model=routing.fast_model,
        description="Runs deterministic budget, pace, duplicate, dietary, and accessibility validation.",
        instruction=(
            "Call validate_itinerary_constraints on {draft_itinerary} using the budget_cap_usd, "
            "pace, dietary_restrictions, and wheelchair_accessible_only from {trip_intake}, plus "
            "estimated_total_usd from {transit_research}. Also call calculate_trip_budget if needed. "
            "Output ONLY the raw JSON object returned by validate_itinerary_constraints."
        ),
        tools=[validate_itinerary_constraints, calculate_trip_budget],
        output_key="validation_report",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    response_presenter = LlmAgent(
        name="response_presenter",
        model=routing.fast_model,
        description=(
            "Persists drafts and handles simulated bookings with Human-in-the-Loop confirmation, "
            "returning a structured TripItinerary response."
        ),
        instruction=(
            "Optionally call save_itinerary_draft with a short safe draft_id (e.g., trip_latest) "
            "and the final JSON — saving unvalidated or high-budget ($250+) drafts pauses for "
            "explicit human approval. Only call book_trip_itinerary when the traveler explicitly "
            "asks to book/confirm, and never claim a booking succeeded until confirmation returns "
            "status='ok'. Present the finalized itinerary matching the TripItinerary schema, "
            "reflecting {draft_itinerary} and {validation_report}. Highlight any remaining caveats "
            "honestly if validation_passed is false."
        ),
        tools=[save_draft_tool, book_trip_tool],
        output_schema=TripItinerary,
        output_key="final_itinerary",
        retry_config=retry,
        after_model_callback=after_model_telemetry,
        before_tool_callback=before_tool_guardrail,
        after_tool_callback=after_tool_telemetry,
    )

    return {
        "intake_router": intake_router,
        "attractions_researcher": attractions_researcher,
        "dining_researcher": dining_researcher,
        "transit_researcher": transit_researcher,
        "itinerary_drafter": itinerary_drafter,
        "budget_validator": budget_validator,
        "response_presenter": response_presenter,
    }


def build_tripcraft_workflow(
    model: str | None = None,
    fast_model: str | None = None,
    reasoning_model: str | None = None,
) -> Workflow:
    """Assemble the ADK 2.x Workflow graph with model routing, HITL stops, and bounded loop."""
    agents = create_sub_agents(
        model=model,
        fast_model=fast_model,
        reasoning_model=reasoning_model,
    )
    research_join = JoinNode(name="research_join")

    return Workflow(
        name="tripcraft_workflow",
        description="Multi-agent synthetic weekend trip planner with parallel research and budget validation.",
        edges=[
            (START, agents["intake_router"]),
            # Parallel research fan-out across attractions, dining, and transit
            (
                agents["intake_router"],
                (
                    agents["attractions_researcher"],
                    agents["dining_researcher"],
                    agents["transit_researcher"],
                ),
            ),
            # Fan-in synchronization before synthesis
            (agents["attractions_researcher"], research_join),
            (agents["dining_researcher"], research_join),
            (agents["transit_researcher"], research_join),
            (research_join, agents["itinerary_drafter"]),
            # Deterministic validation + bounded refinement loop
            (agents["itinerary_drafter"], agents["budget_validator"]),
            (agents["budget_validator"], validator_gate),
            (
                validator_gate,
                {
                    "refine": agents["itinerary_drafter"],
                    "present": agents["response_presenter"],
                },
            ),
        ],
    )
