"""Adding a source from the address of its site, the files of GDELT, and the fixes of the review
that need no database."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import yaml
from minio.error import S3Error

from synoesis.core.config import Settings
from synoesis.core.resources import MACHINE, SHARE, TOKENS
from synoesis.core.storage import MemoryObjectStore
from synoesis.flow import health
from synoesis.flow.discover import discover
from synoesis.flow.manage import SHIPPED
from synoesis.flow.settings import FlowSettings, Follow
from synoesis.ingest.connectors.api.gdelt_files import countries_of, files_to_read
from synoesis.ingest.connectors.base import build_context
from synoesis.ingest.core.registry import build_connector, parse_entry
from synoesis.ingest.core.sheet import missing
from tests.helpers import FakeWeb

SITE = "https://journal.example.sn"
FEED = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Le Journal</title>
<item><title>Le conseil des ministres se reunit a Dakar</title><link>https://journal.example.sn/1</link>
<pubDate>Fri, 01 Jan 2027 10:00:00 GMT</pubDate></item></channel></rss>"""


def look(web: FakeWeb, settings: Settings, url: str, known: dict[str, str] | None = None) -> Any:
    ctx = build_context(
        settings, MemoryObjectStore(), transport=httpx.MockTransport(web.handler),
        sleep=lambda _: None,
    )  # fmt: skip
    return discover(url, settings, known or {}, ctx)


def test_the_feed_announced_by_the_page_becomes_a_sheet_to_confirm(
    web: FakeWeb, settings: Settings
) -> None:
    page = '<html lang="fr"><link rel="alternate" type="application/rss+xml" href="/flux.xml">'
    web.add(f"{SITE}/", page)
    web.add(SITE, page)
    web.add(f"{SITE}/flux.xml", FEED)
    found = look(web, settings, "journal.example.sn")
    assert found["ok"], found
    entry = found["entry"]
    assert (entry["id"], entry["url"]) == ("le-journal", f"{SITE}/flux.xml")
    assert (entry["country"], entry["reliability"]) == ("SN", "F")  # never rated by a machine
    assert missing(parse_entry({**entry, "status": "probation"}, "test")) == []
    again = look(web, settings, SITE, {f"{SITE}/flux.xml": "le-journal"})
    assert not again["ok"] and "déjà suivi" in again["reason"]


@pytest.mark.parametrize("status", [401, 403, 429, 451])
def test_a_refusal_ends_the_search(web: FakeWeb, settings: Settings, status: int) -> None:
    web.add(SITE, "", status=status)
    web.add(f"{SITE}/feed/", FEED)
    found = look(web, settings, SITE)
    assert found["refused"] and str(status) in found["reason"]
    assert "/feed/" not in web.requested_paths()  # no other door is tried


def test_a_refused_feed_ends_the_search_too(web: FakeWeb, settings: Settings) -> None:
    page = '<html lang="fr"><link rel="alternate" type="application/rss+xml" href="/flux.xml">'
    web.add(f"{SITE}/", page)
    web.add(SITE, page)
    web.add(f"{SITE}/flux.xml", "", status=403)
    web.add(f"{SITE}/feed/", FEED)
    found = look(web, settings, SITE)
    assert (found["ok"], found["refused"]) == (False, True)


def test_robots_txt_is_read_first_and_obeyed(web: FakeWeb, settings: Settings) -> None:
    web.add(f"{SITE}/robots.txt", "User-agent: *\nDisallow: /")
    web.add(SITE, "<html>")
    found = look(web, settings, SITE)
    assert found["refused"] and "robots.txt" in found["reason"]
    assert web.requested_paths() == ["/robots.txt"]


def test_a_site_that_is_down_did_not_refuse(web: FakeWeb, settings: Settings) -> None:
    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("x")

    web.routes[f"{SITE}/robots.txt"] = down
    found = look(web, settings, SITE)
    assert not found["ok"] and not found["refused"] and "pas un refus" in found["reason"]
    private = look(web, settings, "http://127.0.0.1:28000")
    assert not private["ok"] and "réseau privé" in private["reason"]


def test_the_shipped_proposals_are_complete_and_free() -> None:
    lines = yaml.safe_load(SHIPPED.read_text(encoding="utf-8"))
    assert len([x for x in lines if x["kind"] == "source"]) == 13
    for line in lines:
        cfg = parse_entry({**line["entry"], "status": "probation"}, "proposals")
        assert missing(cfg) == [] and cfg.auth_type == "none", line["id"]


# --- GDELT --------------------------------------------------------------------------------------


def _row(url: str, place: str, people: str = "", title: str = "Titre") -> str:
    row = [""] * 27
    row[2], row[3], row[4], row[9], row[11] = "1", "exemple.org", url, place, people
    row[26] = f"<PAGE_TITLE>{title}</PAGE_TITLE>"
    return "\t".join(row)


def test_gdelt_files_keep_what_the_user_follows(
    web: FakeWeb, make_ctx: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synoesis.flow import settings as flow

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        rows = [
            _row("https://a.org/1", "4#Bamako, Bamako, Mali#ML#ML01#12#-8#1", title="L&#39;armée"),
            _row("https://a.org/2", "1#Peru#PE#PE#-10#-76#PE"),
            _row("https://a.org/3", "1#Peru#PE#PE#-10#-76#PE", "ahmed tebboune"),
            "ligne abimée",
        ]
        archive.writestr("x.csv", "\n".join(rows))
    root = "https://data.gdeltproject.org/gdeltv2"
    web.add(f"{root}/lastupdate.txt", "1 a http://data.gdeltproject.org/gdeltv2/20270101154500.gkg.csv.zip")  # fmt: skip  # noqa: E501
    web.add(f"{root}/20270101154500.gkg.csv.zip", out.getvalue())
    entry = next(
        x["entry"]
        for x in yaml.safe_load(SHIPPED.read_text("utf-8"))
        if x["id"] == "gdelt-fichiers"
    )
    cfg = parse_entry({**entry, "status": "probation"}, "t")

    def read(follow: Follow) -> list[str]:
        flow._kept.update(at=float("inf"), value=FlowSettings(follow=follow))
        ctx, _ = make_ctx()
        return [i.title for i in build_connector(cfg, ctx).fetch(None)]

    with_cap = {"last_file": "20270101154500", "before": "20270101153000", "left": 3}
    ctx, _ = make_ctx()
    again = build_connector(cfg, ctx, with_cap)
    assert [i.title for i in again.fetch(None)] == ["L'armée"]  # the rest is taken, not lost
    assert read(Follow()) == ["L'armée"]  # the countries of the sheet
    assert read(Follow(countries=["PE"])) == ["Titre", "Titre"]
    assert read(Follow(actors=["Tebboune"])) == ["Titre"]


def test_the_country_kept_is_the_most_quoted() -> None:
    row = [""] * 27
    row[9] = "1#Iran#IR;4#Dakar, Dakar, Senegal#SG;1#Senegal#SG"
    assert countries_of(row) == ["SN", "IR"]


def test_gdelt_catches_up_an_hour_at_most_and_never_reads_twice() -> None:
    assert files_to_read("20270101154500", None) == ["20270101154500"]
    assert files_to_read("20270101154500", "20270101154500") == []
    assert files_to_read("20270101154500", "20270101151500") == ["20270101153000", "20270101154500"]
    assert len(files_to_read("20270101154500", "20261231000000")) == 4


# --- health and advice --------------------------------------------------------------------------


def test_one_setting_is_suggested_according_to_what_blocks() -> None:
    now, pc = datetime(2027, 1, 4, 12), {"memory_mb": 16_000, "cores": 8}
    on = FlowSettings(collect=True, analyse=True, intensity=100)

    def ask(flow: FlowSettings, **waits: float) -> Any:
        names = {"tokens": TOKENS, "machine": MACHINE, "share": SHARE}
        return health.advise(flow, {names[k]: v for k, v in waits.items()}, pc, now)["setting"]

    assert ask(FlowSettings()) == "analyse"
    assert ask(on.model_copy(update={"steps": {**on.steps, "rules": "off"}})) == "steps.rules"
    assert ask(on, tokens=900) == "memory_mb"
    assert ask(on, machine=900) == "translate_scope"
    assert ask(on.model_copy(update={"intensity": 50})) == "intensity"
    assert ask(on, share=900) == "analysis_min"
    assert ask(on) == "sources"


def test_only_an_hour_of_growth_raises_the_alert() -> None:
    now = datetime.now(UTC)

    def line(minutes: int, waiting: int | None) -> dict[str, Any]:
        at = (now - timedelta(minutes=minutes)).isoformat()
        return {"at": at, "flow": {"waiting": waiting}}

    grows = [line(m, 1000 - 5 * m) for m in range(65, -1, -5)]
    assert health.growing(grows, now) == 325
    assert health.growing(grows[6:], now) is None  # half an hour only
    assert health.growing([line(m, 500) for m in range(65, -1, -5)], now) is None
    assert health.growing([line(m, None) for m in range(65, -1, -5)], now) is None


def test_real_shares_are_measured_and_absent_ones_are_not_zero() -> None:
    flow = FlowSettings()
    turns = [{"group": "analysis", "seconds": 30.0}, {"group": "embed", "seconds": 10.0}]
    real = {s["group"]: s["real"] for s in health.shares(turns, flow)}
    assert real == {"analysis": 75, "embed": 25, "translate": 0, "other": 0}
    assert all(s["real"] is None for s in health.shares([], flow))


# --- review -------------------------------------------------------------------------------------


def test_a_store_that_is_down_is_not_an_absent_object() -> None:
    from synoesis.core.storage import MinioObjectStore

    def store(code: str) -> Any:
        found = MinioObjectStore.__new__(MinioObjectStore)
        found.bucket = "b"

        def stat(*_: Any) -> None:
            raise S3Error(None, code, "x", "x", "x", "x")  # type: ignore[arg-type]

        found.client = type("C", (), {"stat_object": staticmethod(stat)})()  # type: ignore[assignment]
        return found

    assert store("NoSuchKey").exists("k") is False
    with pytest.raises(S3Error):
        store("SlowDown").exists("k")


def test_a_text_the_model_cannot_read_does_not_cut_the_service() -> None:
    from pydantic import BaseModel

    from synoesis.llm.budgets import Budget, CircuitBreaker
    from synoesis.llm.provider import FallbackProvider, ProviderUnavailable, RequestRefused

    class Out(BaseModel):
        x: int

    class Refuses:
        name = "groq"

        def generate(self, *_: Any, **__: Any) -> Any:
            raise RequestRefused("HTTP 413")

    breaker = CircuitBreaker(2, 60)
    provider = FallbackProvider([Refuses()], {"groq": breaker})  # type: ignore[list-item]
    for _ in range(5):
        with pytest.raises(ProviderUnavailable):
            provider.generate("s", "u", Out, "light", Budget(1000, 9, 60), "claims")
    assert not breaker.is_open


def test_a_translation_without_an_end_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from synoesis.enrich import runner

    def stuck(*_: Any, **options: Any) -> None:
        raise subprocess.TimeoutExpired("x", options["timeout"])

    monkeypatch.setattr(runner.subprocess, "run", stuck)
    with pytest.raises(RuntimeError, match="without an end"):
        runner.translate_apart(240)


def test_the_screen_says_why_wikidata_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    session: Any = type("S", (), {"scalar": lambda _, __: 12})()
    now, on = datetime(2027, 1, 4, 12), FlowSettings(analyse=True)

    def stage(contact: str) -> Any:
        found = Settings(_env_file=None, contact_email=contact)  # type: ignore[call-arg]
        monkeypatch.setattr(health, "get_settings", lambda: found)
        return health._wikidata(session, on, now, now)

    assert "CONTACT_EMAIL" in stage("change-me@example.org")["reason"]
    assert stage("equipe@example.org") | {"label": ""} == {
        "name": "wikidata", "label": "", "waiting": 12, "in_hour": None, "out_hour": 12,
        "failed": 0, "reason": "", "state": "attend",
    }  # fmt: skip
