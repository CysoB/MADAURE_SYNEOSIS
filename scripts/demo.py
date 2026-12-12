"""`make demo`: three prepared questions and one out-of-scope question against the API."""

from __future__ import annotations

import os
import sys
import textwrap

import httpx

API = os.environ.get("API_BASE_URL", "http://localhost:28000").rstrip("/")
QUESTIONS = [
    "Combien de documents par source cette semaine ?",
    "Que s'est-il passé en Algérie cette semaine ?",
    "Quels séismes importants ont été signalés ces derniers jours ?",
    "Quels scénarios d'escalade au Sahel dans les 3 prochains mois ?",  # out of scope (T2)
]


def show(question: str, r: dict) -> None:
    print("=" * 100)
    print(f"Q : {question}")
    print(
        f"   niveau={r['tier']} intention={r.get('intent')} abstention={r['abstained']}"
        f" tokens={r['usage']['input_tokens'] + r['usage']['output_tokens']}"
    )
    print(textwrap.indent(textwrap.fill(r["answer"], 96), "   "))
    index = {s["chunk_id"]: i for i, s in enumerate(r["sources"], 1)}
    for claim in r["claims"]:
        refs = ",".join(str(index[c["chunk_id"]]) for c in claim["citations"])
        print(f"   - [{claim['epistemic_status']}] {claim['text']} [{refs}]")
    for i, s in enumerate(r["sources"], 1):
        when = s.get("published_at")
        print(f"   [{i}] {s['title'][:80]} - {s['url']} ({s['source_id']}, {when})")
    for row in r["data"][:10]:
        print(f"   · {row}")
    if r["abstained"]:
        print(f"   abstention : {r.get('abstention_reason')}")
    if r["removed_claims"]:
        removed = len(r["removed_claims"])
        print(f"   {removed} assertion(s) retirée(s) par le contrôle des citations")


def main() -> int:
    # In v0.1 every source is still in probation: the demo includes them explicitly.
    print("NB : démo avec include_probation=true (aucune source n'a encore été validée).")
    for question in QUESTIONS:
        response = httpx.post(
            f"{API}/ask", timeout=180, json={"question": question, "include_probation": True}
        )
        response.raise_for_status()
        show(question, response.json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
