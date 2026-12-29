"""The gate refuses a drop beyond the tolerance, and a measure that is missing."""

from scripts.gate import WATCHED, losses

BEFORE = {"routing": {"tier_accuracy": 1.0}, "cache": {"false_answers": 0, "same_served": 0.7}}


def test_a_drop_beyond_the_tolerance_is_refused() -> None:
    assert losses(BEFORE, BEFORE) == []
    small = {**BEFORE, "cache": {"false_answers": 0, "same_served": 0.66}}
    assert losses(BEFORE, small) == []
    wrong = {**BEFORE, "cache": {"false_answers": 1, "same_served": 0.9}}
    assert len(losses(BEFORE, wrong)) == 1
    assert len(losses(BEFORE, {"cache": BEFORE["cache"]})) == 1  # routing not measured


def test_the_gate_watches_prompts_models_routing_and_cache() -> None:
    for path in (
        "synoesis/prompts/research.txt", "synoesis/llm/provider.py", "synoesis/agents/router.py",
        "synoesis/agents/answer_cache.py", "eval/gate.json",
    ):  # fmt: skip
        assert WATCHED.search(path)
    assert not WATCHED.search("frontend/src/app/page.tsx")
