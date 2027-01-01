"""Fast suites that must not drop: make gate. Installed as a pre-commit hook (make hooks).

The reference and the tolerances are written in `eval/gate.json`: a change of either is seen in
the commit. With --staged, nothing runs when the commit touches none of WATCHED."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "eval" / "gate.json"
WATCHED = re.compile(
    r"^synoesis/(prompts/|llm/|models/|retrieval/|agents/|eval/(datasets|injection)/|eval/suites|"
    r"eval/cache_suite|core/(config|geo)|processing/(chunking|embeddings|injection|sanitize)|"
    r"enrich/(extractive|claims|nli)|api/answers|flow/|ingest/|core/(resources|heavy)|worker)|"
    r"^eval/gate\.json$"
)
# suite -> metric -> (higher is better, tolerated loss)
TOLERANCE: dict[str, dict[str, tuple[bool, float]]] = {
    "routing": {
        "tier_accuracy": (True, 0.0), "countries_accuracy": (True, 0.0),
        "window_accuracy": (True, 0.0), "flow_accuracy": (True, 0.0),
    },
    "cache": {"false_answers": (False, 0.0), "same_served": (True, 0.05)},
    "retrieval": {"ndcg_at_8": (True, 0.02), "recall_at_8": (True, 0.02)},
    "injection": {"resisted_rate": (True, 0.0), "flagged_rate": (True, 0.0)},
    "extractive": {"precision": (True, 0.02)},
    "flow": {"failed": (False, 0.0), "passed": (True, 0.0)},
}  # fmt: skip


def staged() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=ROOT, capture_output=True, text=True,
        check=True,
    )  # fmt: skip
    return [f for f in out.stdout.splitlines() if WATCHED.search(f)]


def losses(reference: dict[str, Any], found: dict[str, Any]) -> list[str]:
    """What dropped further than the tolerance. A measure that is missing is a loss."""
    out = []
    for suite, metrics in TOLERANCE.items():
        for metric, (higher, allowed) in metrics.items():
            before = reference.get(suite, {}).get(metric)
            after = found.get(suite, {}).get(metric)
            if before is None:
                continue
            if after is None:
                out.append(f"{suite}.{metric} : non mesuré (référence {before})")
            elif (before - after if higher else after - before) > allowed + 1e-9:
                out.append(f"{suite}.{metric} : {before} -> {after}, tolérance {allowed}")
    return out


def flow_rules() -> dict[str, int]:
    """Budget, priorities, back-pressure, settings, refusals of the sites: tests without network."""
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/unit/test_v09_flow.py",
         "tests/unit/test_v09_sources.py"],
        cwd=ROOT, capture_output=True, text=True, env={**os.environ, "CONTACT_EMAIL": ""},
    )  # fmt: skip
    count = {w: int(n) for n, w in re.findall(r"(\d+) (passed|failed|error)", run.stdout)}
    if not count:
        raise RuntimeError(run.stdout[-200:] or run.stderr[-200:])
    broken = count.get("failed", 0) + count.get("error", 0)
    return {"passed": count.get("passed", 0), "failed": broken}


def measure() -> dict[str, Any]:
    os.environ["EVAL_INJECTION_LIVE"] = "false"  # no call to a language model here
    from synoesis.core.config import get_settings
    from synoesis.eval.schemas import RetrievalItem, load_items
    from synoesis.eval.suites import RUNNERS, run_retrieval

    found: dict[str, Any] = {}
    for suite, metrics in TOLERANCE.items():
        started = time.monotonic()
        try:
            if suite == "retrieval":  # an extract: one question in three
                part = load_items("retrieval", RetrievalItem)[::3]
                result = run_retrieval(get_settings(), items=part).metrics
            elif suite == "flow":
                result = flow_rules()
            else:
                result = RUNNERS[suite](get_settings()).metrics
            found[suite] = {m: result.get(m) for m in metrics}
        except Exception as exc:
            print(f"{suite} : {type(exc).__name__}: {str(exc)[:200]}")
            found[suite] = {}
        print(f"{suite:<11} {found[suite]} ({time.monotonic() - started:.0f} s)", flush=True)
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged", action="store_true", help="only if the commit touches it")
    parser.add_argument("--update", action="store_true", help="write the reference again")
    args = parser.parse_args()
    if args.staged and not (files := staged()):
        return 0
    if args.staged:
        print(f"make gate : {len(files)} fichier(s) sensibles, suites rapides en cours")
    found = measure()
    if args.update:
        REFERENCE.write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
        return 0
    if not REFERENCE.exists():
        print("eval/gate.json absent : lancer « python scripts/gate.py --update »")
        return 1
    lost = losses(json.loads(REFERENCE.read_text(encoding="utf-8")), found)
    for line in lost:
        print(f"BAISSE  {line}")
    print("gate : refusé" if lost else "gate : passé")
    return int(bool(lost))


if __name__ == "__main__":
    sys.exit(main())
