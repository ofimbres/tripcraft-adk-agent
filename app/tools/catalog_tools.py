"""Read-only lookup tools backed by TripCraft's synthetic local JSON catalog."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.schemas import ToolResponse

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@lru_cache(maxsize=8)
def _load_json(filename: str) -> list[dict[str, Any]]:
    path = (DATA_DIR / filename).resolve()
    if path.parent != DATA_DIR.resolve():
        raise ValueError(f"Invalid catalog path: {filename}")
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON list in {filename}")
    return data


def _normalize_city_id(city: str) -> str:
    return city.strip().lower().replace(" ", "_").replace("-", "_")


def search_cities(tag: str = "", max_daily_transit_usd: float = 100.0) -> dict[str, Any]:
    """Search synthetic weekend destinations by optional vibe tag and transit cost.

    Args:
        tag: Optional interest tag such as "coastal", "arts", "nature", "foodie", or "budget".
        max_daily_transit_usd: Maximum acceptable daily transit pass price (0 to 500 USD).

    Returns:
        Structured envelope with keys ``status``, ``data``, and ``error_message``.
    """
    if max_daily_transit_usd < 0 or max_daily_transit_usd > 500:
        return ToolResponse(
            status="error",
            error_message="max_daily_transit_usd must be between 0 and 500.",
        ).model_dump()

    cities = _load_json("cities.json")
    normalized_tag = tag.strip().lower()
    matches = [
        city
        for city in cities
        if city["daily_transit_pass_usd"] <= max_daily_transit_usd
        and (not normalized_tag or normalized_tag in [t.lower() for t in city["tags"]])
    ]
    if not matches:
        return ToolResponse(
            status="not_found",
            data=[],
            error_message=f"No synthetic cities matched tag='{tag}' and pass<={max_daily_transit_usd}.",
        ).model_dump()
    return ToolResponse(status="ok", data={"cities": matches, "count": len(matches)}).model_dump()


def search_attractions(
    city_id: str,
    category: str = "",
    max_cost_usd: float = 200.0,
    wheelchair_accessible_only: bool = False,
) -> dict[str, Any]:
    """Find attractions in a synthetic city matching budget, category, and accessibility.

    Args:
        city_id: City identifier (e.g., ``port_verbena``, ``pinecrest``, ``cinderford``).
        category: Optional category filter (e.g., ``arts``, ``nature``, ``hiking``, ``history``).
        max_cost_usd: Maximum ticket cost per person in USD (0 to 1000).
        wheelchair_accessible_only: When True, return only wheelchair-accessible venues.

    Returns:
        Structured envelope containing matching attractions sorted by rating descending.
    """
    norm_city = _normalize_city_id(city_id)
    if not norm_city:
        return ToolResponse(status="error", error_message="city_id is required.").model_dump()
    if max_cost_usd < 0 or max_cost_usd > 1000:
        return ToolResponse(
            status="error",
            error_message="max_cost_usd must be between 0 and 1000.",
        ).model_dump()

    known_cities = {c["city_id"] for c in _load_json("cities.json")}
    if norm_city not in known_cities:
        return ToolResponse(
            status="not_found",
            error_message=(
                f"Unknown city_id '{city_id}'. Available: {', '.join(sorted(known_cities))}."
            ),
        ).model_dump()

    norm_cat = category.strip().lower()
    matches = [
        item
        for item in _load_json("attractions.json")
        if item["city_id"] == norm_city
        and item["cost_usd"] <= max_cost_usd
        and (not norm_cat or item["category"].lower() == norm_cat)
        and (not wheelchair_accessible_only or item["wheelchair_accessible"])
    ]
    matches.sort(key=lambda x: (-x["rating"], x["cost_usd"]))
    if not matches:
        return ToolResponse(
            status="not_found",
            data=[],
            error_message="No attractions matched the requested filters.",
        ).model_dump()
    return ToolResponse(
        status="ok", data={"city_id": norm_city, "attractions": matches, "count": len(matches)}
    ).model_dump()


def search_restaurants(
    city_id: str,
    meal_slot: str = "",
    dietary_tag: str = "",
    max_cost_usd: float = 150.0,
) -> dict[str, Any]:
    """Find restaurants in a synthetic city filtered by meal slot, diet, and price.

    Args:
        city_id: City identifier (e.g., ``port_verbena``, ``pinecrest``, ``cinderford``).
        meal_slot: Optional meal filter: ``breakfast``, ``lunch``, or ``dinner``.
        dietary_tag: Optional dietary filter: ``vegetarian``, ``vegan``, ``gluten_free``, ``dairy_free``.
        max_cost_usd: Maximum average cost per person in USD (0 to 500).

    Returns:
        Structured envelope containing matching restaurants sorted by rating descending.
    """
    norm_city = _normalize_city_id(city_id)
    valid_slots = {"", "breakfast", "lunch", "dinner"}
    norm_slot = meal_slot.strip().lower()
    if norm_slot not in valid_slots:
        return ToolResponse(
            status="error",
            error_message="meal_slot must be one of: breakfast, lunch, dinner.",
        ).model_dump()
    if max_cost_usd < 0 or max_cost_usd > 500:
        return ToolResponse(
            status="error",
            error_message="max_cost_usd must be between 0 and 500.",
        ).model_dump()

    known_cities = {c["city_id"] for c in _load_json("cities.json")}
    if norm_city not in known_cities:
        return ToolResponse(
            status="not_found",
            error_message=(
                f"Unknown city_id '{city_id}'. Available: {', '.join(sorted(known_cities))}."
            ),
        ).model_dump()

    norm_diet = dietary_tag.strip().lower().replace("-", "_").replace(" ", "_")
    matches = [
        item
        for item in _load_json("restaurants.json")
        if item["city_id"] == norm_city
        and item["avg_cost_usd"] <= max_cost_usd
        and (not norm_slot or norm_slot in [s.lower() for s in item["meal_slots"]])
        and (not norm_diet or norm_diet in [t.lower() for t in item["dietary_tags"]])
    ]
    matches.sort(key=lambda x: (-x["rating"], x["avg_cost_usd"]))
    if not matches:
        return ToolResponse(
            status="not_found",
            data=[],
            error_message="No restaurants matched the requested filters.",
        ).model_dump()
    return ToolResponse(
        status="ok", data={"city_id": norm_city, "restaurants": matches, "count": len(matches)}
    ).model_dump()


def estimate_transit(
    city_id: str,
    days: int = 2,
    include_airport_round_trip: bool = True,
    rides_per_day: int = 4,
) -> dict[str, Any]:
    """Compare single-ride fares vs. daily transit passes for a synthetic city.

    Args:
        city_id: City identifier (e.g., ``port_verbena``, ``pinecrest``, ``cinderford``).
        days: Number of trip days (1 to 7).
        include_airport_round_trip: Include round-trip airport shuttle cost.
        rides_per_day: Estimated local transit hops per day (0 to 20).

    Returns:
        Structured envelope recommending the cheapest transit option and total USD cost.
    """
    if days < 1 or days > 7:
        return ToolResponse(
            status="error", error_message="days must be between 1 and 7."
        ).model_dump()
    if rides_per_day < 0 or rides_per_day > 20:
        return ToolResponse(
            status="error", error_message="rides_per_day must be between 0 and 20."
        ).model_dump()

    norm_city = _normalize_city_id(city_id)
    records = {r["city_id"]: r for r in _load_json("transit.json")}
    record = records.get(norm_city)
    if record is None:
        return ToolResponse(
            status="not_found",
            error_message=f"No transit profile found for city_id '{city_id}'.",
        ).model_dump()

    pass_subtotal = round(record["daily_pass_usd"] * days, 2)
    single_subtotal = round(record["single_ride_usd"] * rides_per_day * days, 2)
    recommended_mode = "daily_pass" if pass_subtotal <= single_subtotal else "single_rides"
    local_total = min(pass_subtotal, single_subtotal)
    shuttle_total = (
        round(record["airport_shuttle_usd"] * 2, 2) if include_airport_round_trip else 0.0
    )

    return ToolResponse(
        status="ok",
        data={
            "city_id": norm_city,
            "mode": record["mode"],
            "days": days,
            "daily_pass_subtotal_usd": pass_subtotal,
            "single_ride_subtotal_usd": single_subtotal,
            "recommended_ticket": recommended_mode,
            "airport_round_trip_usd": shuttle_total,
            "avg_hop_minutes": record["avg_hop_minutes"],
            "estimated_total_usd": round(local_total + shuttle_total, 2),
        },
    ).model_dump()
