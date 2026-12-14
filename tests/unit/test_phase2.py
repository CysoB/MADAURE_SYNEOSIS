from synoesis.analysis.persist import eligible_pairs, stance_decision
from synoesis.llm.fake import guess_category, match_categories


def test_taxonomy_keeps_specific_cues_and_secondaries():
    found = match_categories("Le sommet diplomatique suit l'élection parlementaire.")
    assert found[0] == "domestic_politics"
    assert "diplomacy" in found
    assert guess_category("coupe du monde") == "sport"


def test_stance_version_does_not_overwrite():
    assert stance_decision(None, "hostile") == "insert"
    assert stance_decision("hostile", "hostile") == "accumulate"
    assert stance_decision("hostile", "neutral") == "version"


def test_faction_needs_two_documents():
    once = [("doc-1", "a", "b", "conflict")]
    assert eligible_pairs(once) == {}
    twice = [("doc-1", "a", "b", "conflict"), ("doc-2", "b", "a", "conflict")]
    assert ("a", "b", "conflict") in eligible_pairs(twice)
