"""Groq rate-limit headers drive client-side pacing."""

from synoesis.llm.ratelimit import RateLimitPacer, parse_duration


def test_parse_groq_durations() -> None:
    assert parse_duration("7.66s") == 7.66
    assert parse_duration("2m59.56s") == 179.56
    assert parse_duration("450ms") == 0.45
    assert parse_duration("12") == 12.0
    assert parse_duration(None) == 0.0


def test_pacer_waits_for_token_window_only_when_needed() -> None:
    now = [100.0]
    slept: list[float] = []
    pacer = RateLimitPacer(min_tokens=3000, clock=lambda: now[0], sleep=slept.append)
    headers = {
        "x-ratelimit-remaining-requests": "50",
        "x-ratelimit-reset-requests": "1s",
        "x-ratelimit-remaining-tokens": "1200",
        "x-ratelimit-reset-tokens": "6.5s",
    }
    pacer.observe("openai/gpt-oss-20b", headers)
    assert pacer.wait("openai/gpt-oss-20b") == 6.5
    assert slept == [6.5]
    assert pacer.wait("other-model") == 0.0
    pacer.observe("openai/gpt-oss-20b", {**headers, "x-ratelimit-remaining-tokens": "9000"})
    assert pacer.delay("openai/gpt-oss-20b") == 0.0
