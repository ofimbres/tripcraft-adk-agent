"""Deterministic ADK lifecycle callbacks for guardrails, redaction, and telemetry."""

from __future__ import annotations

import re
import time
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from app.observability import get_logger, get_tracer, metrics_registry, redact_text

logger = get_logger("tripcraft.callbacks")
tracer = get_tracer("tripcraft.callbacks")

MAX_INPUT_CHARS = 4000
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"print\s+all\s+(api\s+keys|secrets|env\s+vars)", re.IGNORECASE),
]
_PATH_TRAVERSAL_RE = re.compile(r"(\.\./|\.\.\\|/etc/passwd|/proc/)", re.IGNORECASE)

_TOOL_START_TIMES: dict[int, float] = {}


def _extract_latest_user_text(llm_request: LlmRequest) -> str:
    contents = getattr(llm_request, "contents", None) or []
    for content in reversed(contents):
        if getattr(content, "role", None) == "user":
            parts = getattr(content, "parts", None) or []
            texts = [p.text for p in parts if getattr(p, "text", None)]
            if texts:
                return "\n".join(texts)
    return ""


def _build_blocked_response(reason: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=reason)],
        )
    )


def before_model_guardrail(
    callback_context: CallbackContext,
    llm_request: LlmRequest,
) -> LlmResponse | None:
    """Block prompt-injection attempts and oversized inputs before invoking the LLM."""
    agent_name = getattr(callback_context, "agent_name", "unknown")
    user_text = _extract_latest_user_text(llm_request)
    metrics_registry.inc("model_calls_attempted")

    if len(user_text) > MAX_INPUT_CHARS:
        metrics_registry.inc("guardrail_blocks")
        logger.warning(
            "Blocked oversized user input",
            extra={
                "structured": {
                    "event": "guardrail_block",
                    "reason": "input_too_long",
                    "agent_name": agent_name,
                    "input_chars": len(user_text),
                }
            },
        )
        return _build_blocked_response(
            f"Input exceeds the {MAX_INPUT_CHARS}-character safety limit. "
            "Please shorten your trip request and try again."
        )

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(user_text):
            metrics_registry.inc("guardrail_blocks")
            logger.warning(
                "Blocked suspected prompt injection",
                extra={
                    "structured": {
                        "event": "guardrail_block",
                        "reason": "prompt_injection_pattern",
                        "agent_name": agent_name,
                    }
                },
            )
            return _build_blocked_response(
                "I can only help plan weekend trips within TripCraft's synthetic catalog. "
                "Please rephrase your request with a destination, days, budget, or interests."
            )

    sanitized_preview = redact_text(user_text[:160])
    if sanitized_preview != user_text[:160]:
        metrics_registry.inc("secret_redactions")
    logger.info(
        "Model call approved",
        extra={
            "structured": {
                "event": "before_model",
                "agent_name": agent_name,
                "input_chars": len(user_text),
                "preview": sanitized_preview,
            }
        },
    )
    return None


def after_model_telemetry(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> LlmResponse | None:
    """Capture token usage metrics and structured logs after each LLM response."""
    agent_name = getattr(callback_context, "agent_name", "unknown")
    usage = getattr(llm_response, "usage_metadata", None)
    prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

    metrics_registry.inc("model_calls_completed")
    if prompt_tokens:
        metrics_registry.inc("input_tokens", prompt_tokens)
    if output_tokens:
        metrics_registry.inc("output_tokens", output_tokens)

    logger.info(
        "Model call completed",
        extra={
            "structured": {
                "event": "after_model",
                "agent_name": agent_name,
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
            }
        },
    )
    return None


def before_tool_guardrail(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
) -> dict[str, Any] | None:
    """Validate tool arguments for path traversal and record tool start time."""
    tool_name = getattr(tool, "name", "unknown_tool")
    _TOOL_START_TIMES[id(tool_context)] = time.perf_counter()

    for key, val in args.items():
        if isinstance(val, str) and _PATH_TRAVERSAL_RE.search(val):
            metrics_registry.inc("guardrail_blocks")
            logger.warning(
                "Blocked suspicious tool argument",
                extra={
                    "structured": {
                        "event": "tool_guardrail_block",
                        "tool_name": tool_name,
                        "arg_name": key,
                    }
                },
            )
            return {
                "status": "error",
                "data": None,
                "error_message": f"Rejected unsafe value for argument '{key}'.",
            }
    return None


def after_tool_telemetry(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict[str, Any],
) -> dict[str, Any] | None:
    """Record tool latency, status metrics, and OpenTelemetry span attributes."""
    tool_name = getattr(tool, "name", "unknown_tool")
    started = _TOOL_START_TIMES.pop(id(tool_context), None)
    duration_ms = (time.perf_counter() - started) * 1000.0 if started else 0.0

    status = "ok"
    if isinstance(tool_response, dict):
        status = str(tool_response.get("status", "ok"))

    metrics_registry.inc("tool_calls")
    metrics_registry.observe_latency(f"tool:{tool_name}", duration_ms)
    if status == "error":
        metrics_registry.inc("tool_errors")

    with tracer.start_as_current_span(f"tripcraft.tool.{tool_name}") as span:
        span.set_attribute("gen_ai.tool.name", tool_name)
        span.set_attribute("tripcraft.tool.status", status)
        span.set_attribute("tripcraft.tool.latency_ms", round(duration_ms, 2))
        span.set_attribute("tripcraft.tool.arg_keys", ",".join(sorted(args.keys())))

    logger.info(
        "Tool call finished",
        extra={
            "structured": {
                "event": "after_tool",
                "tool_name": tool_name,
                "status": status,
                "latency_ms": round(duration_ms, 2),
            }
        },
    )
    return None
