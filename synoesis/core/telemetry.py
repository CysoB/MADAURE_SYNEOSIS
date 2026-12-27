"""OpenTelemetry setup. Spans are exported to Langfuse (OTLP/HTTP) when the
`observability` profile is running; otherwise to a rotating JSONL file (`var/traces/`)
that the admin API reads.

Attribute names follow the OTel GenAI semantic conventions; the conventions are still
"Development", so the opentelemetry packages are pinned in pyproject.toml.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

from synoesis.core.config import Settings

log = logging.getLogger(__name__)

# GenAI semantic convention attribute names (frozen with the pinned semconv version).
GEN_AI_SYSTEM = "gen_ai.system"
GEN_AI_REQUEST_MODEL = "gen_ai.request.model"
GEN_AI_OPERATION = "gen_ai.operation.name"
GEN_AI_INPUT_TOKENS = "gen_ai.usage.input_tokens"
GEN_AI_OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
# SYNOESIS-specific attributes.
SYN_TIER = "synoesis.tier"
SYN_TAINTED = "synoesis.tainted"
SYN_CHUNK_IDS = "synoesis.chunk_ids"
SYN_SOURCE_ID = "synoesis.source_id"
SYN_DOCUMENT_ID = "synoesis.document_id"
SYN_TTFT_MS = "synoesis.ttft_ms"
SYN_BUDGET_LEFT = "synoesis.budget.tokens_left"

TRACE_FILE = "traces.jsonl"
_SECRET_HINTS = ("secret", "password", "api_key", "authorization", "cookie")

_configured = False


def _langfuse_reachable(host: str) -> bool:
    """Langfuse itself, not whatever program holds its port: traces carry questions."""
    try:
        r = httpx.get(f"{host}/api/public/health", timeout=2.0)
        body = r.json()
    except (httpx.HTTPError, ValueError):
        return False
    return r.status_code == 200 and isinstance(body, dict) and "version" in body


class JsonlSpanExporter(SpanExporter):
    """Appends one JSON line per finished span; rotates at `max_bytes`, keeps `keep` files.
    Attributes whose name looks like a secret are never written."""

    def __init__(self, directory: Path, max_bytes: int, keep: int = 5) -> None:
        self.directory = directory
        self.max_bytes = max_bytes
        self.keep = keep
        self._lock = threading.Lock()
        directory.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self.directory / TRACE_FILE

    def _rotate(self) -> None:
        if not self.path.exists() or self.path.stat().st_size < self.max_bytes:
            return
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        self.path.rename(self.directory / f"traces-{stamp}.jsonl")
        for old in sorted(self.directory.glob("traces-*.jsonl"))[: -self.keep]:
            old.unlink(missing_ok=True)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        lines = [json.dumps(span_record(s), ensure_ascii=False, default=str) for s in spans]
        with self._lock:
            self._rotate()
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def span_record(span: ReadableSpan) -> dict[str, Any]:
    ctx = span.get_span_context()
    start, end = span.start_time or 0, span.end_time or 0
    attributes = {
        k: v
        for k, v in (span.attributes or {}).items()
        if not any(hint in k.lower() for hint in _SECRET_HINTS)
    }
    return {
        "trace_id": format(ctx.trace_id, "032x") if ctx else None,
        "span_id": format(ctx.span_id, "016x") if ctx else None,
        "parent_id": format(span.parent.span_id, "016x") if span.parent else None,
        "name": span.name,
        "service": span.resource.attributes.get("service.name"),
        "start": datetime.fromtimestamp(start / 1e9, UTC).isoformat(),
        "duration_ms": round((end - start) / 1e6, 2),
        "status": span.status.status_code.name,
        "attributes": attributes,
    }


def setup_telemetry(service_name: str, settings: Settings) -> None:
    global _configured
    if _configured:
        return
    _configured = True
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    trace.set_tracer_provider(provider)

    secret = settings.langfuse_secret_key.get_secret_value()
    configured = bool(settings.langfuse_host and settings.langfuse_public_key and secret)
    if not configured or not _langfuse_reachable(settings.langfuse_host):
        provider.add_span_processor(
            BatchSpanProcessor(JsonlSpanExporter(settings.traces_dir, settings.traces_max_bytes))
        )
        log.info("Langfuse not reachable: traces written to %s", settings.traces_dir)
        return

    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    token = base64.b64encode(f"{settings.langfuse_public_key}:{secret}".encode()).decode()
    exporter = OTLPSpanExporter(
        endpoint=f"{settings.langfuse_host}/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {token}"},
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    log.info("Tracing exported to Langfuse at %s", settings.langfuse_host)


def get_tracer() -> trace.Tracer:
    return trace.get_tracer("synoesis")


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None
