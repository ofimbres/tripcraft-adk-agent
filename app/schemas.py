"""Pydantic schemas for TripCraft tools, preferences, and final itinerary output."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Pace = Literal["relaxed", "balanced", "packed"]
MealSlot = Literal["breakfast", "lunch", "dinner"]
ToolStatus = Literal["ok", "not_found", "pending_confirmation", "error"]


class ToolResponse(BaseModel):
    """Consistent structured envelope returned by every TripCraft tool."""

    status: ToolStatus
    data: dict[str, Any] | list[Any] | None = None
    error_message: str | None = None


class TravelerPreferences(BaseModel):
    """Persistent traveler preferences recalled across turns and sessions."""

    dietary_restrictions: list[str] = Field(default_factory=list)
    pace: Pace = "balanced"
    max_total_budget_usd: float | None = Field(default=None, ge=0, le=10000)
    wheelchair_accessible_only: bool = False
    interests: list[str] = Field(default_factory=list)


class ItineraryItem(BaseModel):
    """Single activity or meal stop in a day plan."""

    slot: Literal["morning", "lunch", "afternoon", "dinner", "evening"]
    item_id: str
    name: str
    item_type: Literal["attraction", "restaurant"]
    neighborhood: str
    duration_hours: float = Field(ge=0.5, le=8.0)
    cost_usd: float = Field(ge=0.0)
    dietary_tags: list[str] = Field(default_factory=list)
    wheelchair_accessible: bool = True


class DayPlan(BaseModel):
    """Schedule for one trip day."""

    day_number: int = Field(ge=1, le=7)
    theme: str
    items: list[ItineraryItem] = Field(default_factory=list)
    daily_transit_cost_usd: float = Field(default=0.0, ge=0.0)


class BudgetBreakdown(BaseModel):
    """Aggregated cost breakdown across a trip itinerary."""

    attractions_usd: float = Field(ge=0.0)
    dining_usd: float = Field(ge=0.0)
    transit_usd: float = Field(ge=0.0)
    total_usd: float = Field(ge=0.0)
    budget_cap_usd: float = Field(ge=0.0)
    within_budget: bool
    delta_usd: float = Field(description="Positive when under budget, negative when over budget.")


class ValidationReport(BaseModel):
    """Deterministic constraint-check output used to drive the refinement loop."""

    passed: bool
    violations: list[str] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    budget: BudgetBreakdown


class TripItinerary(BaseModel):
    """Structured final itinerary returned by TripCraft."""

    city_id: str
    city_name: str
    days: list[DayPlan] = Field(default_factory=list)
    budget: BudgetBreakdown
    validation_passed: bool
    highlights: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
