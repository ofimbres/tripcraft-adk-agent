"""Unit tests for TripCraft catalog and planning tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.tools.catalog_tools import (
    estimate_transit,
    search_attractions,
    search_cities,
    search_restaurants,
)
from app.tools.planning_tools import (
    calculate_trip_budget,
    recall_trip_preferences,
    save_itinerary_draft,
    save_trip_preference,
    validate_itinerary_constraints,
)


class _FakeMemoryResponse:
    def __init__(self, texts: list[str]) -> None:
        class _Part:
            def __init__(self, text: str) -> None:
                self.text = text

        class _Content:
            def __init__(self, text: str) -> None:
                self.parts = [_Part(text)]

        class _Mem:
            def __init__(self, text: str) -> None:
                self.content = _Content(text)

        self.memories = [_Mem(t) for t in texts]


class _FakeToolContext:
    def __init__(self, memories: list[str] | None = None, fail_memory: bool = False) -> None:
        self.state: dict[str, Any] = {}
        self._memories = memories or []
        self._fail_memory = fail_memory

    async def search_memory(self, query: str) -> _FakeMemoryResponse:
        if self._fail_memory:
            raise ValueError("No memory service configured.")
        return _FakeMemoryResponse(self._memories)


def test_search_cities_by_tag_and_bounds() -> None:
    res = search_cities(tag="coastal")
    assert res["status"] == "ok"
    assert res["data"]["count"] == 1
    assert res["data"]["cities"][0]["city_id"] == "port_verbena"

    bad = search_cities(max_daily_transit_usd=-5)
    assert bad["status"] == "error"

    empty = search_cities(tag="underwater")
    assert empty["status"] == "not_found"


def test_search_attractions_filters_accessibility_and_unknown_city() -> None:
    all_pv = search_attractions("port_verbena")
    assert all_pv["status"] == "ok"
    assert all_pv["data"]["count"] == 5

    acc_pv = search_attractions("port_verbena", wheelchair_accessible_only=True)
    assert acc_pv["status"] == "ok"
    assert all(a["wheelchair_accessible"] for a in acc_pv["data"]["attractions"])
    assert acc_pv["data"]["count"] == 4

    unknown = search_attractions("atlantis")
    assert unknown["status"] == "not_found"
    assert "Available:" in unknown["error_message"]


def test_search_restaurants_diet_and_validation() -> None:
    res = search_restaurants("cinderford", meal_slot="lunch", dietary_tag="vegan")
    assert res["status"] == "ok"
    assert res["data"]["count"] >= 1
    assert all("vegan" in r["dietary_tags"] for r in res["data"]["restaurants"])

    bad_slot = search_restaurants("cinderford", meal_slot="brunch")
    assert bad_slot["status"] == "error"


def test_estimate_transit_prefers_cheaper_option() -> None:
    res = estimate_transit("cinderford", days=2, include_airport_round_trip=True, rides_per_day=5)
    assert res["status"] == "ok"
    assert res["data"]["recommended_ticket"] == "daily_pass"
    assert res["data"]["estimated_total_usd"] == 37.0

    bad = estimate_transit("cinderford", days=10)
    assert bad["status"] == "error"


def test_calculate_trip_budget_and_negative_guard() -> None:
    res = calculate_trip_budget([18.0, 0.0], [14.0, 24.0], 18.0, budget_cap_usd=100.0)
    assert res["status"] == "ok"
    assert res["data"]["within_budget"] is True
    assert res["data"]["total_usd"] == 74.0
    assert res["data"]["delta_usd"] == 26.0

    neg = calculate_trip_budget([-1.0], [], 0.0, budget_cap_usd=100.0)
    assert neg["status"] == "error"


def test_validate_itinerary_detects_all_constraint_violations() -> None:
    days = [
        {
            "day_number": 1,
            "items": [
                {
                    "item_id": "a1",
                    "name": "Trail",
                    "item_type": "attraction",
                    "duration_hours": 5.0,
                    "cost_usd": 45.0,
                    "wheelchair_accessible": False,
                },
                {
                    "item_id": "a1",
                    "name": "Trail",
                    "item_type": "attraction",
                    "duration_hours": 3.0,
                    "cost_usd": 45.0,
                    "wheelchair_accessible": False,
                },
                {
                    "item_id": "r1",
                    "name": "Bistro",
                    "item_type": "restaurant",
                    "duration_hours": 1.5,
                    "cost_usd": 40.0,
                    "dietary_tags": ["vegetarian"],
                },
            ],
        }
    ]
    res = validate_itinerary_constraints(
        days=days,
        budget_cap_usd=100.0,
        transit_cost_usd=10.0,
        pace="relaxed",
        dietary_restrictions=["vegan"],
        wheelchair_accessible_only=True,
    )
    assert res["status"] == "ok"
    report = res["data"]
    assert report["passed"] is False
    joined = " ".join(report["violations"])
    assert "duplicate" in joined
    assert "vegan" in joined
    assert "wheelchair" in joined
    assert "exceeds relaxed cap" in joined
    assert "exceeds budget cap" in joined


def test_validate_itinerary_passes_clean_plan() -> None:
    days = [
        {
            "day_number": 1,
            "items": [
                {
                    "item_id": "pv_attr_01",
                    "name": "Boardwalk",
                    "item_type": "attraction",
                    "duration_hours": 1.5,
                    "cost_usd": 0.0,
                    "wheelchair_accessible": True,
                },
                {
                    "item_id": "pv_rest_01",
                    "name": "Kelp & Crumb Bakery",
                    "item_type": "restaurant",
                    "duration_hours": 1.0,
                    "cost_usd": 14.0,
                    "dietary_tags": ["vegetarian", "vegan"],
                },
            ],
        }
    ]
    res = validate_itinerary_constraints(
        days=days,
        budget_cap_usd=60.0,
        transit_cost_usd=18.0,
        pace="relaxed",
        dietary_restrictions=["vegan"],
        wheelchair_accessible_only=True,
    )
    assert res["status"] == "ok"
    assert res["data"]["passed"] is True
    assert res["data"]["violations"] == []


@pytest.mark.asyncio
async def test_save_and_recall_preferences() -> None:
    ctx = _FakeToolContext(memories=["User prefers indie bookstores."])
    saved = save_trip_preference("dietary_restrictions", "vegan, gluten-free", ctx)  # type: ignore[arg-type]
    assert saved["status"] == "ok"
    assert saved["data"]["preferences"]["dietary_restrictions"] == ["vegan", "gluten_free"]

    bad_key = save_trip_preference("ssn", "123", ctx)  # type: ignore[arg-type]
    assert bad_key["status"] == "error"

    recalled = await recall_trip_preferences("food", ctx)  # type: ignore[arg-type]
    assert recalled["status"] == "ok"
    assert recalled["data"]["session_preferences"]["dietary_restrictions"] == [
        "vegan",
        "gluten_free",
    ]
    assert recalled["data"]["memory_snippets"] == ["User prefers indie bookstores."]

    no_mem_ctx = _FakeToolContext(fail_memory=True)
    fallback = await recall_trip_preferences("food", no_mem_ctx)  # type: ignore[arg-type]
    assert fallback["status"] == "ok"
    assert fallback["data"]["memory_snippets"] == []


def test_save_itinerary_draft_rejects_traversal_and_saves_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.tools.planning_tools as planning_tools

    monkeypatch.setattr(planning_tools, "DRAFTS_DIR", tmp_path)
    ctx = _FakeToolContext()

    bad = save_itinerary_draft("../escape", '{"ok": true}', ctx)  # type: ignore[arg-type]
    assert bad["status"] == "error"

    good = save_itinerary_draft("weekend_01", json.dumps({"city_id": "port_verbena"}), ctx)  # type: ignore[arg-type]
    assert good["status"] == "ok"
    assert (tmp_path / "weekend_01.json").exists()
    assert ctx.state["latest_itinerary"] == {"city_id": "port_verbena"}
