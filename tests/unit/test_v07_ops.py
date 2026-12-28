"""Ops of v0.7: secrets never shown, consent before the backup services, alerts, limits."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from synoesis import envcheck, system
from synoesis.core.config import Settings
from synoesis.llm import consent
from synoesis.llm.provider import FallbackProvider

SECRET = "sk-very-secret-value-0123456789abcdef"


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_the_state_of_a_variable_never_holds_its_value() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}?key={SECRET}")

    settings = _settings(CEREBRAS_API_KEY=SECRET, firms_map_key=SECRET, cerebras_api_key=SECRET)
    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        found = [
            envcheck.check(settings, client, v)
            for v in envcheck.VARIABLES
            if v.name in ("CEREBRAS_API_KEY", "FIRMS_MAP_KEY", "GEMINI_API_KEY")
        ]
    assert [r.state for r in found] == ["invalide", "absente", "invalide"]
    assert SECRET not in json.dumps([r.__dict__ for r in found])


def test_generated_secrets_fill_holes_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    env.write_text(
        "POSTGRES_PASSWORD=change-me-postgres\nDATABASE_URL=postgresql://u:change-me-postgres@h/d\n"
        "MCP_TOKEN=\nAGENT_HMAC_KEY=already-here\n# comment\n", encoding="utf-8",
    )  # fmt: skip
    done = envcheck.generate(env, database_exists=True)
    text = env.read_text(encoding="utf-8")
    token = next(x for x in text.splitlines() if x.startswith("MCP_TOKEN=")).split("=", 1)[1]
    assert len(token) >= 32 and token not in str(done) + capsys.readouterr().out
    assert "AGENT_HMAC_KEY=already-here" in text and "# comment" in text
    assert "POSTGRES_PASSWORD=change-me-postgres" in text  # only the database can change it
    envcheck.generate(env, replace_examples=True, database_exists=False)
    assert "change-me-postgres" not in env.read_text(encoding="utf-8")


class _Named:
    def __init__(self, name: str, answer: str | None) -> None:
        self.name, self.answer = name, answer

    def generate(self, *a: Any) -> str:
        if self.answer is None:
            raise RuntimeError("down")
        return self.answer


@pytest.mark.parametrize(
    ("purpose", "agreed", "answers"),
    [
        ("claims", False, True),
        ("qa", False, False),
        ("qa", True, True),
        ("t2.reporter", False, False),
    ],
)
def test_private_words_wait_for_an_agreement(
    monkeypatch: pytest.MonkeyPatch, purpose: str, agreed: bool, answers: bool
) -> None:
    monkeypatch.setattr(consent, "allowed", lambda: agreed)
    breaker = SimpleNamespace(is_open=False, failure=lambda: None, success=lambda: None)
    both: Any = [_Named("groq", None), _Named("cerebras", "yes")]
    provider = FallbackProvider(both, {"groq": breaker, "cerebras": breaker})  # type: ignore[dict-item]
    if answers:
        assert provider.generate("s", "u", object, "light", None, purpose) == "yes"  # type: ignore[type-var, arg-type]
    else:
        with pytest.raises(Exception, match="accord"):
            provider.generate("s", "u", object, "light", None, purpose)  # type: ignore[type-var, arg-type]


def _line(**changes: Any) -> dict[str, Any]:
    good = {
        "services": {"postgres": "ok"}, "connectors": {"failing": []},
        "quota": {
            "groq/a": {"left": 0.0, "paused": False}, "groq/b": {"left": 9.0, "paused": False},
        },
        "memory": {"total_mb": 2000, "available_mb": 2000}, "disk": {"free_gb": 50},
        "backups": {"last_at": datetime.now(UTC).isoformat()},
    }  # fmt: skip
    return {**good, **changes}


def test_nothing_to_say_when_all_is_well() -> None:
    assert system.problems(_line()) == []


@pytest.mark.parametrize(
    ("change", "rule"),
    [
        ({"services": {"redis": "error: X"}}, "service"),
        ({"connectors": {"failing": [{"id": "a", "failures": 5}]}}, "connector"),
        ({"quota": {"groq/a": {"left": 0.0, "paused": False}}}, "quota"),
        ({"memory": {"total_mb": 5000, "available_mb": 2000}}, "memory"),
        ({"disk": {"free_gb": 3}}, "disk"),
        ({"backups": {"last_at": (datetime.now(UTC) - timedelta(days=3)).isoformat()}}, "backup"),
    ],
)
def test_each_problem_is_said_once(change: dict[str, Any], rule: str) -> None:
    assert [r for r, _, _ in system.problems(_line(**change))] == [rule]


@pytest.mark.parametrize(
    ("status", "body", "langfuse"),
    [(200, '{"status":"OK","version":"3.1"}', True), (401, "{}", False),
     (200, "<html></html>", False), (200, '{"status":"ok"}', False)],
)  # fmt: skip
def test_traces_only_go_to_langfuse(
    status: int, body: str, langfuse: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synoesis.core import telemetry

    monkeypatch.setattr(telemetry.httpx, "get", lambda *a, **k: httpx.Response(status, text=body))
    assert telemetry._langfuse_reachable("http://localhost:23000") is langfuse


def test_the_worker_survives_a_queue_that_does_not_answer() -> None:
    import threading

    import redis

    from synoesis.worker import serve_one

    class Silent:
        def blpop(self, *_: object, **__: object) -> None:
            raise redis.TimeoutError("Timeout reading")

    stop = threading.Event()
    stop.set()  # no real waiting in the test
    serve_one(Silent(), None, None, stop)  # type: ignore[arg-type]


def test_the_endurance_test_ends_with_the_worker_or_a_silent_journal() -> None:
    from datetime import UTC, datetime, timedelta

    from synoesis.system import soak_failure

    now = datetime(2026, 12, 28, 18, tzinfo=UTC)
    fresh = [{"at": (now - timedelta(minutes=4)).isoformat()}]
    old = [{"at": (now - timedelta(minutes=20)).isoformat()}]
    assert soak_failure(True, 7200, fresh, now) == ""
    assert "worker" in soak_failure(False, 7200, fresh, now)
    assert "muet" in soak_failure(True, 7200, old, now)
    assert soak_failure(True, 60, [], now) == ""  # the first sample is still to come
