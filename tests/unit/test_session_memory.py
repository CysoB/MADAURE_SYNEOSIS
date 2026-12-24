"""Session memory resolves follow-up questions without sending the transcript."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from synoesis.agents.graph import apply_context
from synoesis.agents.router import route
from synoesis.agents.schemas import AskContext
from synoesis.agents.session_memory import SessionStore

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
SUBJECT = "Analyse les tensions entre le Mali et l'Algérie depuis septembre 2026."


def _store() -> SessionStore:
    return SessionStore(ttl=timedelta(hours=6), max_turns=8)


def _open(store: SessionStore, user: str = "ana", session: str = "s1") -> None:
    store.record(
        user_id=user,
        session_id=session,
        question=SUBJECT,
        countries=["ML", "DZ"],
        date_from=datetime(2026, 9, 1, tzinfo=UTC),
        date_to=NOW,
        entities=[],
        excerpt="Les tensions documentées portent sur la frontière.",
        stamp="corpus-a",
        now=NOW,
    )


def _resolve(store: SessionStore, question: str, **kwargs):
    return store.resolve(
        user_id=kwargs.get("user", "ana"),
        session_id=kwargs.get("session", "s1"),
        question=question,
        countries=kwargs.get("countries", []),
        date_from=kwargs.get("date_from"),
        date_to=kwargs.get("date_to"),
        stamp=kwargs.get("stamp", "corpus-a"),
        now=kwargs.get("now", NOW),
    )


def test_follow_up_keeps_the_subject_and_the_short_question() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Quels sont les principaux acteurs impliqués ?")
    assert resolved.relation == "follow"
    assert resolved.question == "Quels sont les principaux acteurs impliqués ?"
    assert set(resolved.countries) >= {"ML", "DZ"}
    assert resolved.focus and "Mali" in resolved.focus
    assert SUBJECT not in resolved.question


def test_pronoun_follow_up_keeps_countries() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Et quelle a été l'évolution au cours des trente derniers jours ?")
    assert resolved.relation == "follow"
    assert set(resolved.countries) >= {"ML", "DZ"}
    assert resolved.date_from == NOW - timedelta(days=30)


def test_period_change_replaces_the_previous_window() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(
        store,
        "Et quelle a été l'évolution au cours des trente derniers jours ?",
        date_from=datetime(2026, 9, 1, tzinfo=UTC),
    )
    assert resolved.date_from == NOW - timedelta(days=30)
    assert resolved.date_from != datetime(2026, 9, 1, tzinfo=UTC)


def test_added_country_joins_the_previous_frame() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Compare maintenant avec le Niger.")
    assert resolved.relation == "follow"
    assert set(resolved.countries) >= {"ML", "DZ", "NE"}
    query, routed = apply_context(
        resolved.question,
        route(resolved.question, now=NOW),
        AskContext(
            countries=resolved.countries, focus=resolved.focus, date_from=resolved.date_from
        ),
    )
    assert set(routed.filters.countries) >= {"ML", "DZ", "NE"}
    assert "Mali" in query


def test_comparison_keeps_the_previous_countries() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Compare cette situation avec celle du mois précédent.")
    assert resolved.relation == "follow"
    assert set(resolved.countries) >= {"ML", "DZ"}


def test_new_subject_drops_the_previous_frame() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Quelle est la situation au Yémen cette semaine ?")
    assert resolved.relation == "new"
    assert resolved.focus is None
    assert "YE" in resolved.countries
    assert "ML" not in resolved.countries


def test_long_conversation_is_summarized() -> None:
    store = _store()
    _open(store)
    for index in range(8):
        store.record(
            user_id="ana",
            session_id="s1",
            question=f"Précise le point {index} sur la frontière.",
            countries=["ML", "DZ"],
            date_from=None,
            date_to=None,
            entities=[],
            excerpt="suite",
            stamp="corpus-a",
            now=NOW + timedelta(minutes=index + 1),
        )
    memory = store.get("ana", "s1", NOW + timedelta(minutes=20))
    assert memory is not None
    assert memory.summary
    assert len(memory.turns) <= 4
    resolved = _resolve(
        store, "Quels sont les principaux acteurs impliqués ?", now=NOW + timedelta(minutes=20)
    )
    assert resolved.focus == memory.summary[:240]


def test_expired_memory_is_dropped() -> None:
    store = SessionStore(ttl=timedelta(minutes=30))
    _open(store)
    later = NOW + timedelta(hours=2)
    assert store.get("ana", "s1", later) is None
    resolved = _resolve(store, "Quels sont les principaux acteurs impliqués ?", now=later)
    assert resolved.relation == "clarify"


def test_two_users_do_not_share_a_session() -> None:
    store = _store()
    _open(store, user="ana", session="shared")
    other = _resolve(
        store, "Quels sont les principaux acteurs impliqués ?", user="bruno", session="shared"
    )
    assert other.relation == "clarify"
    assert other.focus is None


def test_reset_forgets_the_conversation() -> None:
    store = _store()
    _open(store)
    store.reset("ana", "s1")
    resolved = _resolve(store, "Approfondis le deuxième point.")
    assert resolved.relation == "clarify"


def test_stale_corpus_asks_for_a_fresh_search() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Quels sont les principaux acteurs impliqués ?", stamp="corpus-b")
    assert resolved.relation == "follow"
    assert resolved.stale is True
    assert resolved.question != "Les tensions documentées portent sur la frontière."


def test_follow_up_that_needs_sources_does_not_reuse_the_excerpt() -> None:
    store = _store()
    _open(store)
    resolved = _resolve(store, "Quelles sources confirment cette affirmation ?")
    assert resolved.relation == "follow"
    assert resolved.question == "Quelles sources confirment cette affirmation ?"
    assert "frontière" not in resolved.question
    assert len(resolved.question) + len(resolved.focus or "") < len(SUBJECT) + 80
