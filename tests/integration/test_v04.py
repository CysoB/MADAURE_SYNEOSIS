"""v0.4 on the real database (isolated `synoesis_test`): journal and new endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from synoesis.api.audit import record
from synoesis.core.config import Settings
from synoesis.core.db import session_scope

pytestmark = pytest.mark.integration


def test_answer_journal_is_append_only(integration_settings: Settings) -> None:
    record("question ?", {"tier": "T1"}, {"answer": "x"}, ["c1"], [], plan_sha256="0" * 64)
    with session_scope() as session:
        assert session.scalar(text("SELECT count(*) FROM answer_audit")) >= 1
    for statement in (
        "UPDATE answer_audit SET question = 'y'",
        "DELETE FROM answer_audit",
        "TRUNCATE answer_audit",
    ):
        with pytest.raises(DBAPIError), session_scope() as session:
            session.execute(text(statement))
    with pytest.raises(DBAPIError), session_scope(readonly=True) as session:
        session.execute(text("SELECT * FROM answer_audit"))


def test_new_endpoints_answer_on_an_empty_base(integration_settings: Settings) -> None:
    from synoesis.api.main import app

    client = TestClient(app)
    for path in (
        "/admin/eval/runs",
        "/admin/eval/comparison",
        "/sources",
        "/kpi",
        "/dashboard",
        "/forecasts/comparison",
        "/scenarios",
        "/timeline/histogram",
    ):
        assert client.get(path).status_code == 200, path
