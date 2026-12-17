"""State-mutating and validation tools for budget checking and preference memory."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from google.adk.tools.tool_context import ToolContext

from app.schemas import BudgetBreakdown, ToolResponse, ValidationReport

DRAFTS_DIR = Path("./data/drafts")
_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
_PACE_MAX_HOURS = {"relaxed": 7.0, "balanced": 9.5, "packed": 12.0}
_ALLOWED_PREFERENCE_KEYS = {
    "dietary_restrictions",
    "pace",
    "max_total_budget_usd",
    "wheelchair_accessible_only",
    "interests",
}


def calculate_trip_budget(
    attraction_costs_usd: list[float],
    dining_costs_usd: list[float],
    transit_cost_usd: float,
    budget_cap_usd: float,
) -> dict[str, Any]:
    """Compute total trip cost and compare it against a user-supplied budget cap.

    Args:
        attraction_costs_usd: Per-person ticket prices for planned attractions.
        dining_costs_usd: Per-person estimated costs for planned meals.
        transit_cost_usd: Total local + airport transit cost for the trip.
        budget_cap_usd: Maximum allowed total budget in USD (0 to 10000).

    Returns:
        Structured envelope containing a ``BudgetBreakdown`` dictionary.
    """
    if budget_cap_usd < 0 or budget_cap_usd > 10000:
        return ToolResponse(
            status="error",
            error_message="budget_cap_usd must be between 0 and 10000.",
        ).model_dump()
    if transit_cost_usd < 0 or any(c < 0 for c in attraction_costs_usd + dining_costs_usd):
        return ToolResponse(
            status="error",
            error_message="Costs must be non-negative.",
        ).model_dump()

    attractions_total = round(sum(attraction_costs_usd), 2)
    dining_total = round(sum(dining_costs_usd), 2)
    transit_total = round(transit_cost_usd, 2)
    total = round(attractions_total + dining_total + transit_total, 2)
    delta = round(budget_cap_usd - total, 2)

    breakdown = BudgetBreakdown(
        attractions_usd=attractions_total,
        dining_usd=dining_total,
        transit_usd=transit_total,
        total_usd=total,
        budget_cap_usd=round(budget_cap_usd, 2),
        within_budget=total <= budget_cap_usd,
        delta_usd=delta,
    )
    return ToolResponse(status="ok", data=breakdown.model_dump()).model_dump()


def validate_itinerary_constraints(
    days: list[dict[str, Any]],
    budget_cap_usd: float,
    transit_cost_usd: float = 0.0,
    pace: str = "balanced",
    dietary_restrictions: list[str] | None = None,
    wheelchair_accessible_only: bool = False,
) -> dict[str, Any]:
    """Deterministically validate a draft itinerary against budget, pace, diet, and access rules.

    Args:
        days: List of day plan dicts, each with ``day_number`` and ``items`` list.
        budget_cap_usd: Total USD cap for the entire trip.
        transit_cost_usd: Estimated total transit USD cost.
        pace: One of ``relaxed`` (max 7h/day), ``balanced`` (9.5h/day), ``packed`` (12h/day).
        dietary_restrictions: Required dietary tags for every restaurant item.
        wheelchair_accessible_only: Require all attractions to be wheelchair accessible.

    Returns:
        Structured envelope containing a ``ValidationReport`` dictionary.
    """
    norm_pace = pace.strip().lower()
    if norm_pace not in _PACE_MAX_HOURS:
        return ToolResponse(
            status="error",
            error_message="pace must be one of: relaxed, balanced, packed.",
        ).model_dump()
    if not days:
        return ToolResponse(
            status="error",
            error_message="days cannot be empty.",
        ).model_dump()

    required_diet = {d.strip().lower().replace("-", "_") for d in (dietary_restrictions or []) if d}
    max_hours = _PACE_MAX_HOURS[norm_pace]

    attraction_costs: list[float] = []
    dining_costs: list[float] = []
    seen_ids: set[str] = set()
    violations: list[str] = []
    suggestions: list[str] = []

    for day in days:
        day_num = day.get("day_number", "?")
        items = day.get("items", [])
        day_hours = 0.0
        for item in items:
            item_id = str(item.get("item_id", "")).strip()
            item_name = str(item.get("name", item_id or "unknown"))
            item_type = str(item.get("item_type", "attraction")).lower()
            cost = float(item.get("cost_usd", 0.0))
            duration = float(item.get("duration_hours", 1.0))
            day_hours += duration

            if item_id:
                if item_id in seen_ids:
                    violations.append(f"Day {day_num}: duplicate stop '{item_name}' ({item_id}).")
                    suggestions.append(
                        f"Replace duplicate stop '{item_name}' with an unvisited venue."
                    )
                seen_ids.add(item_id)

            if item_type == "restaurant":
                dining_costs.append(cost)
                item_tags = {t.strip().lower() for t in item.get("dietary_tags", [])}
                missing_diet = required_diet - item_tags
                if missing_diet:
                    missing_str = ", ".join(sorted(missing_diet))
                    violations.append(
                        f"Day {day_num}: restaurant '{item_name}' lacks dietary tags: {missing_str}."
                    )
                    suggestions.append(
                        f"Swap '{item_name}' for a restaurant tagged with: {missing_str}."
                    )
            else:
                attraction_costs.append(cost)
                if wheelchair_accessible_only and not item.get("wheelchair_accessible", True):
                    violations.append(
                        f"Day {day_num}: attraction '{item_name}' is not wheelchair accessible."
                    )
                    suggestions.append(
                        f"Replace '{item_name}' with a wheelchair-accessible attraction."
                    )

        if day_hours > max_hours:
            violations.append(
                f"Day {day_num}: scheduled {day_hours:.1f}h exceeds {norm_pace} cap ({max_hours:.1f}h)."
            )
            suggestions.append(
                f"Remove or shorten one stop on Day {day_num} to fit within {max_hours:.1f}h."
            )

    budget_result = calculate_trip_budget(
        attraction_costs_usd=attraction_costs,
        dining_costs_usd=dining_costs,
        transit_cost_usd=transit_cost_usd,
        budget_cap_usd=budget_cap_usd,
    )
    if budget_result["status"] != "ok":
        return budget_result

    budget = BudgetBreakdown.model_validate(budget_result["data"])
    if not budget.within_budget:
        overage = abs(budget.delta_usd)
        violations.append(
            f"Total cost ${budget.total_usd:.2f} exceeds budget cap ${budget.budget_cap_usd:.2f} "
            f"by ${overage:.2f}."
        )
        suggestions.append(
            f"Trim at least ${overage:.2f} by swapping paid attractions for free spots or "
            "selecting lower-cost meals."
        )

    report = ValidationReport(
        passed=len(violations) == 0,
        violations=violations,
        suggestions=suggestions,
        budget=budget,
    )
    return ToolResponse(status="ok", data=report.model_dump()).model_dump()


def save_trip_preference(
    preference_key: str,
    preference_value: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Persist a traveler preference in session state for reuse across turns.

    Args:
        preference_key: One of ``dietary_restrictions``, ``pace``, ``max_total_budget_usd``,
            ``wheelchair_accessible_only``, or ``interests``.
        preference_value: Preference value encoded as text (comma-separated for list fields).
        tool_context: Injected ADK tool context providing access to session state.

    Returns:
        Structured envelope confirming the updated preferences snapshot.
    """
    key = preference_key.strip()
    if key not in _ALLOWED_PREFERENCE_KEYS:
        return ToolResponse(
            status="error",
            error_message=(
                f"Unsupported preference_key '{key}'. Allowed: "
                f"{', '.join(sorted(_ALLOWED_PREFERENCE_KEYS))}."
            ),
        ).model_dump()

    prefs: dict[str, Any] = dict(tool_context.state.get("user:preferences", {}))
    raw_val = preference_value.strip()

    if key in {"dietary_restrictions", "interests"}:
        prefs[key] = [v.strip().lower().replace("-", "_") for v in raw_val.split(",") if v.strip()]
    elif key == "max_total_budget_usd":
        try:
            budget_val = float(raw_val)
        except ValueError:
            return ToolResponse(
                status="error", error_message="max_total_budget_usd must be numeric."
            ).model_dump()
        if budget_val < 0 or budget_val > 10000:
            return ToolResponse(
                status="error",
                error_message="max_total_budget_usd must be between 0 and 10000.",
            ).model_dump()
        prefs[key] = budget_val
    elif key == "wheelchair_accessible_only":
        prefs[key] = raw_val.lower() in {"true", "1", "yes"}
    elif key == "pace":
        norm_pace = raw_val.lower()
        if norm_pace not in _PACE_MAX_HOURS:
            return ToolResponse(
                status="error",
                error_message="pace must be one of: relaxed, balanced, packed.",
            ).model_dump()
        prefs[key] = norm_pace

    tool_context.state["user:preferences"] = prefs
    return ToolResponse(
        status="ok",
        data={"updated_key": key, "preferences": prefs},
    ).model_dump()


async def recall_trip_preferences(
    query: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Recall traveler preferences from current session state and long-term memory.

    Args:
        query: Search hint describing what preferences to recall (e.g., ``dietary budget``).
        tool_context: Injected ADK tool context.

    Returns:
        Structured envelope containing session preferences and any long-term memory snippets.
    """
    session_prefs = dict(tool_context.state.get("user:preferences", {}))
    memory_snippets: list[str] = []
    try:
        response = await tool_context.search_memory(query or "travel preferences")
        for memory in getattr(response, "memories", [])[:5]:
            content = getattr(memory, "content", None)
            parts = getattr(content, "parts", None) or []
            for part in parts:
                text = getattr(part, "text", None)
                if text:
                    memory_snippets.append(text[:300])
    except ValueError:
        # Raised when no MemoryService is attached in minimal runner configurations.
        memory_snippets = []

    return ToolResponse(
        status="ok",
        data={
            "session_preferences": session_prefs,
            "memory_snippets": memory_snippets,
        },
    ).model_dump()


def save_itinerary_draft(
    draft_id: str,
    itinerary_json: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Validate and save an itinerary draft to session state and local JSON storage.

    Args:
        draft_id: Safe alphanumeric/hyphen/underscore identifier (max 64 chars).
        itinerary_json: Valid JSON object representing the itinerary draft.
        tool_context: Injected ADK tool context.

    Returns:
        Structured envelope with saved draft metadata.
    """
    clean_id = draft_id.strip()
    if not _SAFE_ID_RE.match(clean_id):
        return ToolResponse(
            status="error",
            error_message="draft_id must match ^[a-zA-Z0-9_-]{1,64}$.",
        ).model_dump()
    try:
        payload = json.loads(itinerary_json)
    except json.JSONDecodeError as exc:
        return ToolResponse(
            status="error",
            error_message=f"itinerary_json is not valid JSON: {exc.msg}",
        ).model_dump()
    if not isinstance(payload, dict):
        return ToolResponse(
            status="error",
            error_message="itinerary_json must decode to a JSON object.",
        ).model_dump()

    tool_context.state["latest_itinerary"] = payload

    DRAFTS_DIR.mkdir(parents=True, exist_ok=True)
    target = (DRAFTS_DIR / f"{clean_id}.json").resolve()
    if target.parent != DRAFTS_DIR.resolve():
        return ToolResponse(status="error", error_message="Invalid draft path.").model_dump()
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return ToolResponse(
        status="ok",
        data={"draft_id": clean_id, "saved_path": str(target)},
    ).model_dump()
