"""Unit tests for observability redaction, JSONL span export, and metrics registry."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from app.observability import (
    JsonFormatter,
    JsonlSpanExporter,
    MetricsRegistry,
    redact_text,
    sanitize_mapping,
)


def test_redact_text_and_sanitize_mapping() -> None:
    fake_google_key = "AIza" + "SyDummyExampleValue1234567890abcd"
    raw = f"key={fake_google_key} and Bearer abc.def.ghi"
    redacted = redact_text(raw)
    assert "AIzaSy" not in redacted
    assert "abc.def.ghi" not in redacted
    assert redacted.count("[REDACTED]") == 2

    clean = sanitize_mapping(
        {"api_key": "super-secret", "nested": {"password": "pw", "city": "port_verbena"}}
    )
    assert clean["api_key"] == "[REDACTED]"
    assert clean["nested"]["password"] == "[REDACTED]"
    assert clean["nested"]["city"] == "port_verbena"


def test_json_formatter_emits_structured_redacted_json() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="tripcraft.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    record.structured = {"event": "unit", "token": "secret-token"}  # type: ignore[attr-defined]
    parsed = json.loads(formatter.format(record))
    assert parsed["event"] == "unit"
    assert parsed["token"] == "[REDACTED]"
    assert "timestamp" in parsed


def test_jsonl_span_exporter_writes_sanitized_spans(tmp_path: Path) -> None:
    out_file = tmp_path / "spans.jsonl"
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(JsonlSpanExporter(out_file)))
    tracer = provider.get_tracer("test")

    with tracer.start_as_current_span("tripcraft.test.span") as span:
        span.set_attribute("gen_ai.tool.name", "search_cities")
        span.set_attribute("api_key", "should-be-redacted")

    lines = out_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["name"] == "tripcraft.test.span"
    assert payload["attributes"]["api_key"] == "[REDACTED]"
    assert payload["attributes"]["gen_ai.tool.name"] == "search_cities"


def test_metrics_registry_summary() -> None:
    reg = MetricsRegistry()
    reg.inc("tool_calls", 3)
    reg.observe_latency("tool:search_cities", 1.5)
    reg.observe_latency("tool:search_cities", 3.5)
    snap = reg.snapshot()
    assert snap["counters"]["tool_calls"] == 3
    assert snap["latencies"]["tool:search_cities"]["count"] == 2.0
    assert snap["latencies"]["tool:search_cities"]["max_ms"] == 3.5
