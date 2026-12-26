"""Verification of v0.7: long passages read by sentences, doubtful claims judged together."""

from __future__ import annotations

from synoesis.agents.t2.investigation import for_reporter
from synoesis.agents.t2.protocol import Evidence, T2Claim
from synoesis.agents.verification import JudgeOutput, Verifier, readings


class LastSentenceNli:
    """Reads only short texts, as the real model does when the fact comes late."""

    def scores(self, premise: str, hypothesis: str) -> dict[str, float]:
        hit = len(premise) < 260 and hypothesis.lower() in premise.lower()
        return {"entailment": 0.95 if hit else 0.05, "neutral": 0.05, "contradiction": 0.0}


def _claim(text: str, *ids: str) -> T2Claim:
    return T2Claim(text=text, evidence_ids=list(ids), epistemic_status="reported_claim")


def _evidence(name: str, text: str, kind: str = "chunk") -> Evidence:
    return Evidence(id=name, kind=kind, text=text, reliability="B")


def test_a_fact_far_down_a_passage_is_found() -> None:
    text = "The council met on Monday to discuss the budget of the region. " * 5
    text += "Mali banned 22 local associations. The decision takes effect at once."
    proof = {"a": _evidence("a", text)}
    found = Verifier(LastSentenceNli()).check(
        _claim("Mali banned 22 local associations", "a"), proof
    )
    assert found.verdict == "supported"
    assert readings([proof["a"]])[0] == text


def test_doubtful_claims_are_judged_in_one_call_and_keep_their_own_verdict() -> None:
    calls: list[int] = []

    def judge(cases: list[tuple[T2Claim, list[Evidence]]]) -> list[JudgeOutput]:
        calls.append(len(cases))
        return [
            JudgeOutput(verdict="supported" if "JNIM" in c.text else "unsupported", reason="r")
            for c, _ in cases
        ]

    proof = {"r": _evidence("r", "Mali — conflict → JNIM", "relation")}
    claims = [_claim("Mali fights JNIM", "r"), _claim("Mali fights Peru", "r")]
    result = Verifier(LastSentenceNli(), group_judge=judge).verify(claims, proof)
    assert calls == [2]
    assert [c.verdict for c in result.checks] == ["supported", "unsupported"]
    assert result.faithfulness == 0.5  # what is removed still counts as a failure


def test_a_failed_judge_never_supports() -> None:
    def judge(cases: list[tuple[T2Claim, list[Evidence]]]) -> list[JudgeOutput]:
        raise RuntimeError("no quota")

    proof = {"r": _evidence("r", "Mali — conflict → JNIM", "relation")}
    result = Verifier(LastSentenceNli(), group_judge=judge).verify([_claim("x y", "r")], proof)
    assert result.checks[0].verdict == "weak"


def test_the_reporter_reads_cited_passages_first_and_copies_once() -> None:
    evidence = {
        n: _evidence(n, t) for n, t in (("a", "Same text"), ("b", "same  text"), ("c", "Other"))
    }
    chosen = for_reporter(evidence, [_claim("x", "c")])
    assert [e.id for e in chosen] == ["c", "a"]


def test_the_day_of_publication_is_read_with_the_passage() -> None:
    proof = _evidence("a", "Missiles were fired this Wednesday.").model_copy(
        update={"published_at": "2026-12-09T09:58:36+00:00"}
    )
    assert "Published on 9 December 2026. Missiles were fired this Wednesday." in readings([proof])
