"""Prometheus metrics shared by the API and the worker."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

ASK_TOTAL = Counter("synoesis_ask_total", "QA requests", ["tier", "abstained"])
ASK_LATENCY = Histogram(
    "synoesis_ask_latency_seconds",
    "QA end-to-end latency",
    ["tier"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 45),
)
LLM_TOKENS = Counter("synoesis_llm_tokens_total", "LLM tokens", ["provider", "direction"])
LLM_ERRORS = Counter("synoesis_llm_errors_total", "LLM call failures", ["provider"])
CITATIONS_REMOVED = Counter("synoesis_citations_removed_total", "Claims dropped by citation check")
INGEST_ITEMS = Counter("synoesis_ingest_items_total", "Ingested items", ["source_id", "outcome"])
INGEST_ERRORS = Counter("synoesis_ingest_errors_total", "Ingestion run failures", ["source_id"])
INJECTION_FLAGS = Counter("synoesis_injection_flags_total", "Documents flagged", ["detector"])
OUTBOX_PROCESSED = Counter("synoesis_outbox_processed_total", "Outbox events", ["outcome"])
HTTP_LATENCY = Histogram(
    "synoesis_http_request_seconds",
    "API latency per endpoint (time to response headers for streams)",
    ["method", "path", "status"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10),
)
LLM_RATE_LIMITED = Counter("synoesis_llm_rate_limited_total", "LLM 429 responses", ["provider"])
ENRICH_QUEUE = Gauge(
    "synoesis_enrich_pending", "Documents waiting for an enrichment step", ["step"]
)
