"""From the address of a site to a source ready to be confirmed: its feed or its sitemap, what its
robots.txt says, its answer, its language. A refusal is an answer: nothing is tried around it."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx

from synoesis.core.config import Settings
from synoesis.core.geo import country_from_name
from synoesis.core.netguard import refuse_private_url
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import IngestContext, build_context
from synoesis.ingest.core.robots import RobotsDisallowed, RobotsUnreachable
from synoesis.processing.language import detect_language
from synoesis.processing.normalize import html_to_text, parse_datetime

REFUSALS = (401, 402, 403, 406, 429, 451)
MAX_TRIES = 6
_LINK = re.compile(r"<link\b[^>]*>", re.I)
_ATTRIBUTE = re.compile(r"""([a-z:-]+)\s*=\s*["']([^"']*)["']""", re.I)
_LANG = re.compile(r"""<html[^>]*\blang=["']([a-z]{2})""", re.I)
_SITE = re.compile(r"""property=["']og:site_name["'][^>]*content=["']([^"']+)""", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_MAP = re.compile(r"^\s*sitemap:\s*(\S+)", re.I | re.M)
GENERIC = {"com", "org", "net", "info", "int", "io", "co", "eu", "news", "tv", "me", "media"}


class Refused(Exception):
    """The site says no. The message is shown as it is."""


class PathRefused(Refused):
    """robots.txt closes this address only: another one the site announces may be open."""


def _get(ctx: IngestContext, url: str) -> httpx.Response:
    refuse_private_url(url)
    try:
        response = ctx.get(url, check_robots=True, retries=0)
    except RobotsDisallowed as exc:
        raise PathRefused("robots.txt du site interdit cette adresse aux robots.") from exc
    except RobotsUnreachable as exc:
        raise ValueError(
            "Site injoignable : robots.txt ne répond pas. Ce n'est pas un refus : réessayer."
        ) from exc
    if response.status_code in REFUSALS:
        raise Refused(f"Le site refuse l'accès (HTTP {response.status_code}).")
    return response


def feed_links(page: str, base: str) -> list[str]:
    """Feeds the page itself announces."""
    out = []
    for tag in _LINK.findall(page[:400_000]):
        found = {k.lower(): v for k, v in _ATTRIBUTE.findall(tag)}
        kind = found.get("type", "").lower()
        feed = "alternate" in found.get("rel", "").lower() and ("rss" in kind or "atom" in kind)
        comments = "comment" in (found.get("href", "") + found.get("title", "")).lower()
        if feed and not comments:
            out.append(urljoin(base, found.get("href", "")))
    return list(dict.fromkeys(out))


def source_id(name: str, host: str, known: set[str]) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40]
    if len(base) < 3:
        base = re.sub(r"[^a-z0-9]+", "-", host.removeprefix("www.").lower()).strip("-")
    out, n = base, 2
    while out in known:
        out, n = f"{base}-{n}", n + 1
    return out


def read_feed(content: bytes) -> dict[str, Any] | None:
    parsed = feedparser.parse(content)
    if not parsed.entries:
        return None
    dates = [
        d
        for e in parsed.entries
        if (d := parse_datetime(e.get("published_parsed") or e.get("updated_parsed")))
    ]
    titles = [html_to_text(e.get("title", "")) for e in parsed.entries]
    return {
        "title": html_to_text(parsed.feed.get("title", "")), "entries": len(parsed.entries),
        "last_at": max(dates).astimezone(UTC).isoformat() if dates else None,
        "titles": [t for t in titles if t][:5],
    }  # fmt: skip


def country_of(host: str) -> str | None:
    """Only a national domain says a country; the user corrects it."""
    last = host.rpartition(".")[2].lower()
    if last in GENERIC or len(last) != 2:
        return None
    return "GB" if last == "uk" else last.upper()


def discover(
    url: str, settings: Settings, known: dict[str, str], ctx: IngestContext | None = None
) -> dict[str, Any]:
    """`known`: {address of a feed already followed: source id}."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    own = ctx is None
    ctx = ctx or build_context(settings, MemoryObjectStore())
    steps: list[dict[str, Any]] = []
    try:
        return _discover(url, ctx, known, steps)
    except Refused as exc:
        return {"ok": False, "refused": True, "reason": str(exc), "steps": steps}
    except ValueError as exc:
        return {"ok": False, "refused": False, "reason": str(exc), "steps": steps}
    except httpx.HTTPError as exc:
        reason = f"Site injoignable ({type(exc).__name__}). Ce n'est pas un refus."
        return {"ok": False, "refused": False, "reason": reason, "steps": steps}
    finally:
        if own:
            ctx.http.close()


def _discover(
    url: str, ctx: IngestContext, known: dict[str, str], steps: list[dict[str, Any]]
) -> dict[str, Any]:
    page = _get(ctx, url)
    steps.append({"url": url, "status": page.status_code})
    page.raise_for_status()
    here, text = str(page.url), page.text
    if found := read_feed(page.content):
        return _ready(here, "rss", found, "", known, steps)
    parts = urlsplit(here)
    root = f"{parts.scheme}://{parts.netloc}"
    candidates = [*feed_links(text, here), f"{root}/feed/", f"{root}/rss.xml"]
    for candidate in list(dict.fromkeys(candidates))[:MAX_TRIES]:
        try:
            answer = _get(ctx, candidate)
        except PathRefused as exc:
            steps.append({"url": candidate, "status": None, "note": str(exc)})
            continue
        steps.append({"url": candidate, "status": answer.status_code})
        if answer.status_code == 200 and (found := read_feed(answer.content)):
            return _ready(str(answer.url), "rss", found, text, known, steps)
    robots = ctx.http.get(f"{root}/robots.txt", follow_redirects=True)
    maps = _MAP.findall(robots.text) if robots.status_code == 200 else []
    for candidate in sorted(maps, key=lambda m: "news" not in m.lower())[:2]:
        answer = _get(ctx, candidate)
        steps.append({"url": candidate, "status": answer.status_code})
        count = answer.text.count("<loc>") if answer.status_code == 200 else 0
        if count:
            found = {"title": "", "entries": count, "last_at": None, "titles": []}
            return _ready(candidate, "sitemap", found, text, known, steps)
    return {
        "ok": False, "refused": False, "steps": steps,
        "reason": "Aucun flux ni plan de site annoncé par ce site.",
    }  # fmt: skip


def _ready(
    url: str, kind: str, found: dict[str, Any], page: str, known: dict[str, str],
    steps: list[dict[str, Any]],
) -> dict[str, Any]:  # fmt: skip
    host = urlsplit(url).netloc
    site = _SITE.search(page) or _TITLE.search(page)
    name = (found["title"] or (html_to_text(site.group(1)) if site else "") or host)[:80].strip()
    spoken = _LANG.search(page)
    language = detect_language(" . ".join(found["titles"]), spoken.group(1) if spoken else None)
    if already := known.get(url.rstrip("/")):
        return {
            "ok": False, "refused": False, "steps": steps,
            "reason": f"Ce flux est déjà suivi : {already}.",
        }  # fmt: skip
    guessed = country_of(host) or country_from_name(name)
    now = datetime.now(UTC)
    return {
        "ok": True, "refused": False, "reason": "", "steps": steps, "feed": found,
        "entry": {
            "id": source_id(name, host, set(known.values())), "name": name, "kind": kind,
            "url": url, "language": language or "fr", "country": guessed, "categories": ["general"],
            "reliability": "F", "source_kind": "média", "schedule": f"{now.minute} */2 * * *",
            "max_items": 40, "license": "Conditions de l'éditeur, métadonnées seulement",
        },
    }  # fmt: skip
