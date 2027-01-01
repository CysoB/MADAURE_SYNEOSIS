"""How old a data is at each step, by family of sources, against the target written for it.

Measured from the times kept with each document, never estimated: a step without a time in the
window is « not measured », not zero."""

from __future__ import annotations

import threading
import time
from typing import Any

from sqlalchemy import text

from synoesis.core.config import Settings
from synoesis.core.db import session_scope
from synoesis.flow.settings import current

# Older than this when it was collected: an archive found with a new source, not a delay.
ARCHIVE = "7 days"
MIN_DOCUMENTS = 5
STEPS = ("collection", "index", "analysis", "translation")
_DOCS = f"""
with docs as (
  select d.id, d.published_at, d.collected_at,
         case when s.id like 'ucdp%' then 'conflits (UCDP)' when s.id like 'reference-%'
              then 'référence' else coalesce(s.source_kind, 'autre') end as family
  from documents d join sources s on s.id = d.source_id
  where d.collected_at > now() - make_interval(hours => :hours)
), waits as (
  select family, 'collection' as step, collected_at - published_at as wait from docs
   where published_at <= collected_at and published_at > collected_at - interval '{ARCHIVE}'
  union all
  select family, 'index', min(o.processed_at) - collected_at from docs
    join outbox o on o.aggregate_id = docs.id::text and o.aggregate_type = 'document'
     and o.processed_at >= collected_at
     and o.created_at > now() - make_interval(hours => :hours)
   group by docs.id, family, collected_at
  union all
  select family, 'analysis', p.done_at - collected_at from docs
    join processing_steps p on p.document_id = docs.id and p.step = 'claims'
   where p.done_at >= collected_at
  union all
  select family, 'translation', min(t.finished_at) - collected_at from docs
    join llm_tasks t on t.ref = docs.id::text and t.kind = 'translate' and t.status = 'done'
     and t.finished_at >= collected_at
   group by docs.id, family, collected_at
)
select family, step, count(*) as documents,
       percentile_cont(0.5) within group (order by extract(epoch from wait)) / 60 as median,
       percentile_cont(0.95) within group (order by extract(epoch from wait)) / 60 as p95
from waits group by family, step order by family, step
"""
_CHANGES = """
select (select count(*) from document_versions where replaced_at > now() - make_interval(hours => :hours)) as modified,
       (select count(*) from documents where retracted_at > now() - make_interval(hours => :hours)) as retracted,
       (select count(*) from claims where withdrawn_at > now() - make_interval(hours => :hours)) as claims_withdrawn,
       (select count(*) from documents where recheck_at is not null) as awaiting_recheck
"""


def freshness(settings: Settings, hours: int = 24) -> dict[str, Any]:
    with session_scope(readonly=True) as session:
        rows = session.execute(text(_DOCS), {"hours": hours}).mappings().all()
        changed = dict(session.execute(text(_CHANGES), {"hours": hours}).mappings().one())
    targets = {**settings.freshness_targets_min, **current().freshness}
    families: dict[str, dict[str, Any]] = {}
    for row in rows:
        family = families.setdefault(
            row["family"],
            {
                "family": row["family"],
                "target_min": targets.get(row["family"]),
                "steps": dict.fromkeys(STEPS),
            },
        )
        family["steps"][row["step"]] = {
            "documents": row["documents"],
            "median_min": round(float(row["median"]), 1), "p95_min": round(float(row["p95"]), 1),
        }  # fmt: skip
    for family in families.values():
        found, target = family["steps"]["collection"], family["target_min"]
        family["late"] = (
            None
            if found is None or target is None or found["documents"] < MIN_DOCUMENTS
            else found["median_min"] > target
        )
    return {"hours": hours, "families": list(families.values()), "changes": changed}


_kept: dict[str, Any] = {}
_lock = threading.Lock()


def late_families(settings: Settings) -> list[dict[str, Any]]:
    """For the alerts: read again every ten minutes at most."""
    with _lock:
        if not _kept or time.monotonic() - _kept["at"] > 600:
            _kept.update(at=time.monotonic(), found=freshness(settings)["families"])
        found = _kept["found"]
    return [
        {
            "family": f["family"], "target_min": f["target_min"],
            "median_min": f["steps"]["collection"]["median_min"],
        }
        for f in found if f["late"]
    ]  # fmt: skip


_ROUTES = """
select coalesce(response->>'flow', 'before-v0.8') as flow, count(*) as questions,
       count(*) filter (where input_tokens + output_tokens = 0 and response->>'cache' is null) as without_model,
       count(*) filter (where response->>'cache' is not null) as cached,
       avg(input_tokens + output_tokens) as tokens,
       percentile_cont(0.5) within group (order by nullif(latency_ms, 0)) as latency_ms,
       count(*) filter (where abstained) as abstained,
       count(*) filter (where response->>'degraded' is not null) as degraded,
       sum(jsonb_array_length(coalesce(response->'claims', '[]'))) as claims,
       sum(jsonb_array_length(coalesce(response->'removed_claims', '[]'))) as removed
from qa_traces where asked_at > now() - make_interval(days => :days)
group by 1 order by questions desc
"""


def route_costs(days: int = 7) -> list[dict[str, Any]]:
    """What each way of answering costs and gives. Faithfulness: share of the sentences written
    that the verifier kept (null when no sentence was written)."""
    with session_scope(readonly=True) as session:
        rows = session.execute(text(_ROUTES), {"days": days}).mappings().all()
    out = []
    for row in rows:
        written = int(row["claims"] or 0) + int(row["removed"] or 0)
        out.append(
            {
                "flow": row["flow"], "questions": row["questions"],
                "without_model": row["without_model"], "cached": row["cached"],
                "tokens_per_question": round(float(row["tokens"] or 0)),
                "latency_p50_ms": None if row["latency_ms"] is None else round(row["latency_ms"]),
                "abstained": row["abstained"], "degraded": row["degraded"],
                "faithfulness": round(int(row["claims"] or 0) / written, 3) if written else None,
            }
        )  # fmt: skip
    return out
