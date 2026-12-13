"""Doctor output stays free of credential values."""

from __future__ import annotations

import httpx

from synoesis.core.config import Settings
from synoesis.doctor import check_local, check_newsletters, check_ntfy

SECRET = "synoesis-doctor-must-not-print-this-value"


def test_exception_detail_keeps_only_the_class_name() -> None:
    from synoesis.doctor import _error

    detail = _error(RuntimeError(f"GET https://ntfy.sh/{SECRET} failed"))
    assert detail == "RuntimeError"
    assert SECRET not in detail


def test_rendered_checks_omit_topics_and_feed_urls() -> None:
    settings = Settings(
        ntfy_topic=SECRET,
        newsletter_feeds=f"https://kill-the-newsletter.com/feeds/{SECRET}.xml",
        agent_hmac_key="k" * 32,
        llm_provider="groq",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<?xml version='1.0'?><feed></feed>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    checks = [
        *check_local(settings),
        *check_newsletters(settings, client),
        check_ntfy(settings, client, notify=False),
    ]
    rendered = " ".join(f"{c.name} {c.status} {c.detail}" for c in checks)
    assert SECRET not in rendered
    assert "kill-the-newsletter.com" not in rendered
    assert any(c.name == "NTFY_TOPIC" and c.status == "OK" for c in checks)
    assert any(c.name.startswith("NEWSLETTER_FEEDS") and c.status == "OK" for c in checks)
