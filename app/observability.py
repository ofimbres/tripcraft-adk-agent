"""OpenTelemetry tracing, structured JSON logging with redaction, and in-process metrics."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|token|secret|password|authorization|cookie|credential)", re.IGNORECASE
)
_SECRET_VALUE_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{20,}"),
    re.compile(r"ghp_[0-9A-Za-z]{20,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE),
]

_TELEMETRY_CONFIGURED = False
_TELEMETRY_LOCK = threading.Lock()


def redact_text(value: str) -> str:
    """Replace secret-like substrings with a safe placeholder."""
    redacted = value
    for pattern in _SECRET_VALUE_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def sanitize_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive keys and secret-like strings in log dicts."""
    clean: dict[str, Any] = {}
    for key, val in payload.items():
        if _SENSITIVE_KEY_RE.search(str(key)):
            clean[key] = "[REDACTED]"
        elif isinstance(val, dict):
            clean[key] = sanitize_mapping(val)
        elif isinstance(val, str):
            clean[key] = redact_text(val)
        elif isinstance(val, list):
            clean[key] = [redact_text(v) if isinstance(v, str) else v for v in val]
        else:
            clean[key] = val
    return clean


class JsonFormatter(logging.Formatter):
    """Structured JSON log formatter enriched with active OpenTelemetry trace context."""

    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span()
        span_ctx = span.get_span_context() if span else None
        trace_id = format(span_ctx.trace_id, "032x") if span_ctx and span_ctx.is_valid else None
        span_id = format(span_ctx.span_id, "016x") if span_ctx and span_ctx.is_valid else None

        entry: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "trace_id": trace_id,
            "span_id": span_id,
        }
        extra_fields = getattr(record, "structured", None)
        if isinstance(extra_fields, dict):
            entry.update(sanitize_mapping(extra_fields))
        if record.exc_info:
            entry["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def get_logger(name: str = "tripcraft") -> logging.Logger:
    """Return a logger configured with structured JSON output on stdout."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    return logger


class JsonlSpanExporter(SpanExporter):
    """Writes OpenTelemetry spans to a local JSONL file for zero-setup inspection."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self._path.open("a", encoding="utf-8") as handle:
                for span in spans:
                    ctx = span.context
                    start_ns = span.start_time or 0
                    end_ns = span.end_time or start_ns
                    record = {
                        "name": span.name,
                        "trace_id": format(ctx.trace_id, "032x") if ctx else None,
                        "span_id": format(ctx.span_id, "016x") if ctx else None,
                        "parent_span_id": (
                            format(span.parent.span_id, "016x") if span.parent else None
                        ),
                        "duration_ms": round((end_ns - start_ns) / 1_000_000, 3),
                        "status": span.status.status_code.name,
                        "attributes": sanitize_mapping(dict(span.attributes or {})),
                    }
                    handle.write(json.dumps(record, default=str) + "\n")
            return SpanExportResult.SUCCESS
        except OSError:
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        return None


class MetricsRegistry:
    """Thread-safe in-process registry for counters and latency summaries."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = defaultdict(int)
        self._latencies_ms: dict[str, list[float]] = defaultdict(list)
        self._started_at = time.time()

    def inc(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] += amount

    def observe_latency(self, name: str, duration_ms: float) -> None:
        with self._lock:
            bucket = self._latencies_ms[name]
            bucket.append(round(duration_ms, 2))
            if len(bucket) > 500:
                del bucket[: len(bucket) - 500]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            latency_summary: dict[str, dict[str, float]] = {}
            for key, values in self._latencies_ms.items():
                if not values:
                    continue
                ordered = sorted(values)
                p95_idx = min(len(ordered) - 1, int(len(ordered) * 0.95))
                latency_summary[key] = {
                    "count": float(len(ordered)),
                    "avg_ms": round(sum(ordered) / len(ordered), 2),
                    "p95_ms": ordered[p95_idx],
                    "max_ms": ordered[-1],
                }
            return {
                "uptime_seconds": round(time.time() - self._started_at, 1),
                "counters": dict(self._counters),
                "latencies": latency_summary,
            }

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._latencies_ms.clear()


metrics_registry = MetricsRegistry()


def configure_telemetry(exporter_override: str | None = None) -> TracerProvider:
    """Initialize OpenTelemetry tracing once per process based on env vars.

    Supported ``OTEL_EXPORTER`` values: ``jsonl`` (default), ``console``, ``otlp``, ``none``.
    """
    global _TELEMETRY_CONFIGURED
    with _TELEMETRY_LOCK:
        existing = trace.get_tracer_provider()
        if _TELEMETRY_CONFIGURED and isinstance(existing, TracerProvider):
            return existing

        service_name = os.getenv("OTEL_SERVICE_NAME", "tripcraft-adk-agent")
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))

        exporter_mode = (exporter_override or os.getenv("OTEL_EXPORTER") or "jsonl").lower()
        if exporter_mode == "otlp":
            endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
            if endpoint:
                provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        elif exporter_mode == "console":
            provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
        elif exporter_mode == "jsonl":
            jsonl_path = os.getenv("OTEL_JSONL_PATH", "./traces/spans.jsonl")
            provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter(jsonl_path)))

        trace.set_tracer_provider(provider)
        _TELEMETRY_CONFIGURED = True
        return provider


def get_tracer(name: str = "tripcraft") -> trace.Tracer:
    """Return an OpenTelemetry tracer bound to the active provider."""
    return trace.get_tracer(name)
