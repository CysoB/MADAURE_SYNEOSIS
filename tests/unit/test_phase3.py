from synoesis.analysis.communities import detect
from synoesis.analysis.correlate import choose_kind
from synoesis.analysis.rank import fuse, overlap_boost


def test_similarity_is_not_causality():
    kind = choose_kind(
        causal=False,
        influence=False,
        shared_documents=0,
        shared_entities=0,
        days=2,
        similarity=0.91,
        categories_differ=True,
    )
    assert kind == "thematic"


def test_causal_cue_outranks_similarity():
    kind = choose_kind(
        causal=True,
        influence=True,
        shared_documents=1,
        shared_entities=1,
        days=1,
        similarity=0.9,
        categories_differ=True,
    )
    assert kind == "documented_causality"


def test_influence_needs_its_own_evidence():
    kind = choose_kind(
        causal=False,
        influence=True,
        shared_documents=0,
        shared_entities=2,
        days=3,
        similarity=0.2,
        categories_differ=True,
    )
    assert kind == "potential_influence"


def test_sparse_graph_yields_no_community():
    found = detect([("a", "b", 1.0, "stance", "ally")])
    assert found["groups"] == []
    assert found["reason"]


def test_fusion_keeps_both_rankings():
    order = fuse(["event:1", "event:2"], ["document:9", "event:2"])
    keys = [key for key, _score in order]
    assert keys[0] == "event:2"
    assert "document:9" in keys
    assert overlap_boost("mali niger", "Situation au Mali", 0.2) > 0.2
