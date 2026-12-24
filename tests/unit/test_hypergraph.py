from types import SimpleNamespace
from uuid import uuid4

from synoesis.analysis.hypergraph import (
    annotate_group,
    assign_roles,
    build_candidates,
    classify_interaction,
    compare_windows,
    confidence_for,
    coverage_stats,
    ensemble_links,
    evolve_groups,
    quote_supports_stance,
    recurrent_groups,
    role_changes,
)


def _event(entities, confirmation="single_source"):
    return SimpleNamespace(
        id=uuid4(),
        title="Réunion citée",
        category="diplomacy",
        country_code="ML",
        entity_ids=entities,
        confirmation_level=confirmation,
        confidence=None,
        time_from=None,
        time_to=None,
    )


def _claim(event_id, entities, **extra):
    payload = dict(
        id=uuid4(), event_id=event_id, entity_ids=entities, document_id=uuid4(), confidence=0.6
    )
    payload.update(extra)
    return SimpleNamespace(**payload)


def _entity(name, entity_type="person"):
    return SimpleNamespace(id=uuid4(), name=name, aliases=[], entity_type=entity_type)


def test_binary_event_is_not_a_hyperedge():
    left, right = uuid4(), uuid4()
    event = _event([left, right])
    assert build_candidates([event], [_claim(event.id, [left, right])]) == []


def test_three_cited_entities_form_one_hyperedge():
    nodes = [uuid4(), uuid4(), uuid4()]
    event = _event(nodes, confirmation="corroborated")
    found = build_candidates([event], [_claim(event.id, nodes[:2]), _claim(event.id, nodes)])
    assert len(found) == 1
    assert found[0]["interaction_type"] == "diplomatic"
    assert found[0]["roles"][str(nodes[0])]["role"] == "undetermined"
    assert found[0]["roles"][str(nodes[0])]["claim_id"]
    assert found[0]["confidence"] == 0.55
    assert "alliance" not in found[0]["signature"]


def test_entity_absent_from_claims_is_dropped():
    nodes = [uuid4(), uuid4(), uuid4(), uuid4()]
    event = _event(nodes)
    found = build_candidates([event], [_claim(event.id, nodes[:3])])
    assert [item for item in found[0]["members"]] == nodes[:3]


def test_recurrent_group_needs_two_shared_events():
    a, b, c, d = "a", "b", "c", "d"
    once = recurrent_groups([("e1", {a, b, c})])
    assert once["groups"] == []
    repeated = recurrent_groups([("e1", {a, b, c}), ("e2", {a, b, c, d})])
    assert repeated["groups"]
    assert repeated["groups"][0]["kind"] == "recurrent_interaction"
    assert repeated["groups"][0]["not_a_faction"] is True


def test_compare_flags_a_documentation_surge():
    left = [
        {
            "signature": "event:1",
            "confidence": 0.4,
            "members": ["a"],
            "title": "un",
            "event_id": "1",
        }
    ]
    right = [
        {
            "signature": "event:2",
            "confidence": 0.4,
            "members": ["b"],
            "title": "deux",
            "event_id": "2",
        }
    ]
    result = compare_windows(left, right, left_documents=10, right_documents=20)
    assert result["appeared"][0]["title"] == "deux"
    assert result["disappeared"][0]["title"] == "un"
    assert "couverture" in result["note"]


def test_large_member_set_is_not_treated_as_certain():
    assert confidence_for("widely_reported", 20, None) == 0.3


def test_organizer_role_requires_the_verb_and_the_name():
    host = _entity("Bamako")
    guest = _entity("Niamey")
    other = _entity("Ouagadougou")
    event = _event([host.id, guest.id, other.id])
    claim = _claim(
        event.id,
        [host.id, guest.id, other.id],
        subject="Bamako",
        predicate="accueille",
        object="Niamey et Ouagadougou",
        quote="Bamako accueille Niamey et Ouagadougou",
    )
    roles = assign_roles(
        [host.id, guest.id, other.id], [claim], {host.id: host, guest.id: guest, other.id: other}
    )
    assert roles[str(host.id)]["role"] == "organizer"
    assert roles[str(host.id)]["claim_id"] == str(claim.id)
    assert "accueille" in roles[str(host.id)]["justification"]
    assert roles[str(guest.id)]["role"] == "undetermined"


def test_signale_par_does_not_become_an_observer():
    entity = _entity("Institut")
    claim = _claim(
        uuid4(),
        [entity.id],
        subject="Institut",
        predicate="signalé par",
        object="une dépêche",
        quote="Institut",
    )
    roles = assign_roles([entity.id], [claim], {entity.id: entity})
    assert roles[str(entity.id)]["role"] == "undetermined"


def test_conflicting_roles_stay_undetermined():
    entity = _entity("Bamako")
    first = _claim(
        uuid4(),
        [entity.id],
        subject="Bamako",
        predicate="accueille",
        object="les parties",
        quote="Bamako accueille",
    )
    second = _claim(
        uuid4(),
        [entity.id],
        subject="Bamako",
        predicate="a été sanctionné",
        object="par le conseil",
        quote="Bamako a été sanctionné",
    )
    roles = assign_roles([entity.id], [first, second], {entity.id: entity})
    assert roles[str(entity.id)]["role"] == "undetermined"
    assert "différents" in roles[str(entity.id)]["justification"]


def test_sanction_verb_sets_the_interaction_and_the_target():
    people = [_entity(name) for name in ("Alpha Diallo", "Mariam Traore", "Conseil")]
    event = _event([item.id for item in people])
    event.category = "other"
    claim = _claim(
        event.id,
        [item.id for item in people],
        subject="Alpha Diallo et Mariam Traore",
        predicate="ont été sanctionnés",
        object="par le Conseil",
        quote="Alpha Diallo et Mariam Traore ont été sanctionnés par le Conseil",
    )
    found = build_candidates([event], [claim], people)
    assert found[0]["interaction_type"] == "sanction"
    assert found[0]["type_basis"] == "claim"
    assert found[0]["type_claim_id"] == str(claim.id)
    assert found[0]["roles"][str(people[0].id)]["role"] == "target"


def test_same_coverage_is_a_reprint_not_a_repeated_interaction():
    groups = recurrent_groups(
        [("e1", {"a", "b", "c"}), ("e2", {"a", "b", "c"})],
        story_of={"e1": "story", "e2": "story"},
    )
    assert groups["groups"][0]["kind"] == "media_reprint"
    assert groups["groups"][0]["not_a_faction"] is True


def test_duplicate_document_is_not_an_independent_source():
    stats = coverage_stats(
        ["d1", "d2"],
        {
            "d1": {"source_id": "monde", "origin_cluster_id": "c1", "duplicate_of": None},
            "d2": {"source_id": "reuters", "origin_cluster_id": "c1", "duplicate_of": "d1"},
        },
    )
    assert stats["duplicate_documents"] == 1
    assert stats["independent_sources"] == 1
    assert stats["independent_origins"] == 1


def test_group_profile_counts_distinct_events_and_sources():
    group = {
        "members": ["a", "b", "c"],
        "kind": "recurrent_interaction",
        "not_a_faction": True,
        "reading": "hypothèse",
        "central": ["a"],
        "shared_edges": ["s1", "s2"],
        "edge_ids": ["e1", "e2"],
    }
    edges = [
        {
            "id": "e1",
            "event_id": "ev1",
            "story_id": "s1",
            "members": ["a", "b", "c"],
            "category": "diplomacy",
            "confidence": 0.5,
            "valid_from": None,
            "document_ids": ["d1"],
        },
        {
            "id": "e2",
            "event_id": "ev2",
            "story_id": "s2",
            "members": ["a", "b", "c"],
            "category": "diplomacy",
            "confidence": 0.4,
            "valid_from": None,
            "document_ids": ["d2", "d3"],
        },
    ]
    documents = {
        "d1": {"source_id": "monde", "origin_cluster_id": "o1", "duplicate_of": None},
        "d2": {"source_id": "reuters", "origin_cluster_id": "o2", "duplicate_of": None},
        "d3": {"source_id": "reuters", "origin_cluster_id": "o2", "duplicate_of": "d2"},
    }
    profile = annotate_group(group, edges, documents)
    assert profile["hyperedge_count"] == 2
    assert profile["event_count"] == 2
    assert profile["story_count"] == 2
    assert profile["document_count"] == 3
    assert profile["independent_sources"] == 2
    assert profile["duplicate_documents"] == 1
    assert profile["not_a_faction"] is True


def test_split_group_is_fragmentation():
    left = [{"members": ["a", "b", "c", "d"], "story_count": 2, "label": "ensemble"}]
    right = [
        {"members": ["a", "b"], "story_count": 1, "label": "premier"},
        {"members": ["c", "d"], "story_count": 1, "label": "second"},
    ]
    result = evolve_groups(left, right, volume_ratio=1.0)
    assert result["fragmented"][0]["change"] == "fragmentation"
    assert result["fragmented"][0]["not_a_faction"] is True
    assert result["disappeared"] == []


def test_new_group_during_a_coverage_surge_is_not_a_formation():
    right = [{"members": ["a", "b", "c"], "story_count": 1, "label": "nouveau"}]
    result = evolve_groups([], right, volume_ratio=2.0)
    assert result["formed"] == []
    assert result["possible_coverage"][0]["change"] == "possible_coverage"


def test_role_change_needs_two_specific_roles():
    left = [
        {
            "members": ["a"],
            "roles": {
                "a": {
                    "role": "participant",
                    "claim_id": "c1",
                    "confidence": 0.5,
                    "quote": "participe",
                }
            },
        }
    ]
    right = [
        {
            "members": ["a"],
            "roles": {
                "a": {"role": "target", "claim_id": "c2", "confidence": 0.5, "quote": "sanctionné"}
            },
        }
    ]
    changes = role_changes(left, right)
    assert changes[0]["from"] == "participant"
    assert changes[0]["to"] == "target"
    assert changes[0]["claim_id"] == "c2"
    vague = [
        {
            "members": ["a"],
            "roles": {"a": {"role": "undetermined", "claim_id": "c0", "confidence": 0.2}},
        }
    ]
    assert role_changes(vague, right) == []


def test_category_without_a_verb_stays_undetermined():
    typed = classify_interaction("sport", [])
    assert typed["interaction_type"] == "undetermined"
    assert typed["type_basis"] == "none"


def _edge(edge_id, country, kind, members, story="s1"):
    return {
        "id": edge_id,
        "country": country,
        "interaction_type": kind,
        "story_id": story,
        "title": edge_id,
        "members": members,
    }


def test_military_co_citation_links_two_countries_without_declaring_hostility():
    edges = [
        _edge(
            "h1",
            "RU",
            "military",
            [
                {"id": "moscow", "name": "Moscow", "type": "place", "country": "RU"},
                {"id": "ukraine", "name": "Ukraine", "type": "place", "country": "UA"},
                {"id": "writer", "name": "Rehina", "type": "person", "country": None},
            ],
        )
    ]
    links = ensemble_links(edges, [])
    assert links["homes"]["ukraine"] == "UA"
    assert links["homes"]["writer"] == "RU"
    link = links["country_links"][0]
    assert {link["a"], link["b"]} == {"RU", "UA"}
    assert link["label"] == "Militaire"
    assert link["tone"] == "tension"
    assert "hostilité déclarée" in link["reading"]
    assert links["entity_links"] == []


def test_undetermined_co_citation_is_not_an_alliance():
    edges = [
        _edge(
            "h2",
            "US",
            "undetermined",
            [
                {"id": "us", "name": "United States", "type": "place", "country": "US"},
                {"id": "il", "name": "Israel", "type": "place", "country": "IL"},
                {"id": "envoy", "name": "Envoy", "type": "person", "country": None},
            ],
        )
    ]
    link = ensemble_links(edges, [])["country_links"][0]
    assert link["label"] == "Co-citation"
    assert link["tone"] == "citation"


def test_warning_and_world_war_do_not_draw_a_conflict():
    assert quote_supports_stance("Heatwave warnings have been issued", "conflict") is False
    assert (
        quote_supports_stance("avant le début de la première guerre mondiale", "conflict") is False
    )
    assert quote_supports_stance("26 civils tués dans des frappes russes", "conflict") is True
    edges = [
        _edge(
            "h3",
            "AU",
            "undetermined",
            [
                {"id": "au", "name": "Australia", "type": "place", "country": "AU"},
                {"id": "vic", "name": "Victoria", "type": "place", "country": "AU"},
                {"id": "tas", "name": "Tasmania", "type": "place", "country": "AU"},
            ],
        )
    ]
    links = ensemble_links(
        edges,
        [
            {
                "source": "au",
                "target": "vic",
                "stance": "conflict",
                "confidence": 0.7,
                "quote": "Heatwave warnings have been issued",
                "claim_id": "c",
            }
        ],
    )
    assert links["entity_links"] == []


def test_supported_stance_stays_an_inference_between_entities():
    edges = [
        _edge(
            "h4",
            "UA",
            "military",
            [
                {"id": "ua", "name": "Ukraine", "type": "place", "country": "UA"},
                {"id": "kyiv", "name": "Kyiv", "type": "place", "country": "UA"},
                {"id": "ru", "name": "Russia", "type": "place", "country": "RU"},
            ],
        )
    ]
    links = ensemble_links(
        edges,
        [
            {
                "source": "ua",
                "target": "kyiv",
                "stance": "conflict",
                "confidence": 0.7,
                "quote": "frappes sur la ville",
                "claim_id": "c2",
            }
        ],
    )
    assert links["entity_links"][0]["label"] == "Indice : conflit"
    assert "attestée" in links["entity_links"][0]["reading"]
    country = next(
        item for item in links["country_links"] if {item["a"], item["b"]} == {"RU", "UA"}
    )
    assert country["label"] == "Militaire"
    assert "conflict" not in country["stances"]


def test_alliance_cue_between_two_countries_is_labeled_alliance():
    edges = [
        _edge(
            "h5",
            "FR",
            "diplomatic",
            [
                {"id": "fr", "name": "France", "type": "place", "country": "FR"},
                {"id": "de", "name": "Germany", "type": "place", "country": "DE"},
                {"id": "lead", "name": "Lead", "type": "person", "country": None},
            ],
        )
    ]
    links = ensemble_links(
        edges,
        [
            {
                "source": "fr",
                "target": "de",
                "stance": "ally",
                "confidence": 0.65,
                "quote": "une alliance défensive",
                "claim_id": "c3",
            }
        ],
    )
    link = links["country_links"][0]
    assert link["label"] == "Alliance"
    assert link["tone"] == "rapprochement"
    assert links["entity_links"][0]["stance"] == "ally"
