"""Contract of the /investigations routes (service and database replaced by doubles)."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from synoesis.api.main import app
from synoesis.api.routes import investigations


def _row(status: str, steps: list[dict[str, Any]]) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        question="Compare le Mali et le Niger",
        status=status,
        faithfulness=0.8,
        partial=False,
        tokens=1200,
        created_at=datetime.now(UTC),
        finished_at=None,
        route={},
        plan=None,
        plan_sha256="ab" * 32,
        steps=steps,
        result={"answer": "x"},
        error=None,
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    started: list[str] = []

    def start(question: str, route: Any, max_parallel: int = 1) -> uuid.UUID:
        started.append(route.tier.value)
        return uuid.uuid4()

    monkeypatch.setattr(investigations.service, "start", start)
    app.state.started = started
    return TestClient(app)


def test_create_requires_a_t2_route_unless_forced(client: TestClient) -> None:
    simple = client.post("/investigations", json={"question": "Combien de documents par source ?"})
    assert simple.status_code == 409
    t2 = client.post(
        "/investigations",
        json={"question": "Compare la situation sécuritaire au Mali et au Niger depuis un mois"},
    )
    assert t2.status_code == 202 and t2.json()["route"]["tier"] == "T2"
    forced = client.post(
        "/investigations", json={"question": "Combien de documents par source ?", "force": True}
    )
    assert forced.status_code == 202
    assert app.state.started == ["T2", "T0"]


def test_stream_replays_steps_in_order_then_done(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = [
        {"kind": k, "at": "t", "data": {}}
        for k in ("route", "plan", "worker.start", "worker.end", "verdicts", "answer")
    ]
    row = _row("done", steps)
    monkeypatch.setattr(investigations, "_load", lambda _id: row)
    response = client.get(f"/investigations/{row.id}/stream")
    kinds = [line[7:] for line in response.text.splitlines() if line.startswith("event: ")]
    assert kinds == ["route", "plan", "worker.start", "worker.end", "verdicts", "answer", "done"]


def test_running_investigation_without_worker_becomes_interrupted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = SimpleNamespace(status="running")
    executed: list[Any] = []

    class FakeSession:
        def get(self, model: Any, key: Any) -> Any:
            return row

        def execute(self, stmt: Any) -> None:
            executed.append(stmt)

        def expunge(self, obj: Any) -> None:
            pass

    @contextmanager
    def scope(readonly: bool = False) -> Any:
        yield FakeSession()

    monkeypatch.setattr(investigations, "session_scope", scope)
    monkeypatch.setattr(investigations.service, "is_active", lambda _id: False)
    assert investigations._load(uuid.uuid4()).status == "interrupted"
    assert executed
