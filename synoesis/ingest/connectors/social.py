"""Public posts: Bluesky (Jetstream, no key) and Telegram channels (web preview).

Every post is a claim by its author (« revendication ») from a source that cannot be judged
(grade F). It may start an event, never confirm one. Only text and metadata are kept: no
image, no video, no private channel, no login.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from synoesis.core.geo import _fold
from synoesis.ingest.connectors.base import Connector, RobotsDisallowed
from synoesis.ingest.core.models import RawItem, SourceConfig

NATURE = "revendication"
TITLE = 140
_LINK = re.compile(r"https?://\S+")
_CHANNEL = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
_DID = re.compile(r"did:(?:plc|web):[A-Za-z0-9._:%-]+")


def headline(text: str) -> str:
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    line = _LINK.sub("", line).strip() or text.strip()
    return line if len(line) <= TITLE else line[: TITLE - 1].rsplit(" ", 1)[0] + "…"


def keyword_pattern(keywords: list[str]) -> re.Pattern[str] | None:
    """Whole words, accents and Arabic spelling variants ignored. Arabic words take the
    usual prefixes (« والجزائر »)."""
    words = sorted({_fold(k) for k in keywords if k.strip()}, key=len, reverse=True)
    if not words:
        return None
    return re.compile(rf"(?<!\w)(?:[وفبلك]?)(?:{'|'.join(map(re.escape, words))})(?!\w)")


# --- Bluesky --------------------------------------------------------------------------------


async def _listen(url: str, seconds: float) -> AsyncIterator[str]:
    import websockets

    # No keepalive ping: the run is short, and a busy machine would answer it too late.
    async with websockets.connect(
        url, open_timeout=30, max_size=1_000_000, ping_interval=None
    ) as ws:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=left)
            except (TimeoutError, websockets.ConnectionClosed):
                return  # what was received before a cut is kept
            yield raw if isinstance(raw, str) else raw.decode("utf-8")


def listen(url: str, seconds: float) -> Iterator[str]:
    """Messages one by one: a replayed hour is 270 000 messages, never held in memory."""
    with asyncio.Runner() as runner:
        messages = _listen(url, seconds)
        try:
            while True:
                try:
                    yield runner.run(anext(messages))  # type: ignore[arg-type]
                except StopAsyncIteration:
                    return
        finally:
            runner.run(messages.aclose())  # type: ignore[attr-defined]


class BlueskyConnector(Connector):
    """Listens for a few seconds at each run: a sample, not the whole network."""

    kind = "bluesky"
    channel = "bluesky"
    stream: Callable[[str, float], Iterable[str]] = staticmethod(listen)
    pattern: re.Pattern[str] | None = None

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        keywords, accounts = cfg.params.get("keywords") or [], cfg.params.get("accounts") or []
        if not keywords and not accounts:
            raise ValueError(f"source {cfg.id!r} (bluesky) needs `keywords` or `accounts`")
        if bad := [a for a in accounts if not _DID.fullmatch(a)]:
            raise ValueError(f"source {cfg.id!r}: accounts are DIDs, not {bad[0]!r}")

    def stream_url(self, since: datetime | None = None) -> str:
        query = [("wantedCollections", "app.bsky.feed.post")]
        if not self.cfg.params.get("keywords"):  # accounts only: the server filters
            query += [("wantedDids", did) for did in self.cfg.params["accounts"][:100]]
        replay = min(21600, int(self.cfg.params.get("replay_s", 0)))
        if since is not None:  # what the last run already heard is not asked again
            replay = min(replay, max(60, int(time.time() - since.timestamp())))
        if replay:
            # The server replays the last minutes faster than they happened.
            query.append(("cursor", str(int((time.time() - replay) * 1_000_000))))
        return f"{self.cfg.endpoint}?{urlencode(query)}"

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        if self.ctx.quota is not None:
            self.ctx.quota.take(1)
        seconds = min(90.0, float(self.cfg.params.get("listen_s", 30)))
        kept: list[tuple[str, dict[str, Any]]] = []
        self.pattern = keyword_pattern(self.cfg.params.get("keywords") or [])
        for raw in self.stream(self.stream_url(since), seconds):
            post = self.parse(raw)
            if post is not None:
                kept.append((raw, post))
            if len(kept) >= self.cfg.max_items:
                break
        if not kept:
            return
        # Only the posts that match are archived.
        data = "\n".join(raw for raw, _ in kept).encode("utf-8")
        raw_ref, sha = self.ctx.store_raw(self.cfg.id, data, "application/x-ndjson", ".ndjson")
        for _, post in kept:
            yield self.item(raw_ref=raw_ref, sha256=sha, **post)

    def parse(self, raw: str) -> dict[str, Any] | None:
        try:
            message = json.loads(raw)
            commit = message.get("commit") or {}
            record = commit.get("record") or {}
            if commit.get("operation") != "create" or not isinstance(record.get("text"), str):
                return None
            did, rkey = message["did"], commit["rkey"]
        except (ValueError, KeyError, AttributeError):
            return None
        text = record["text"].strip()
        languages = [str(code)[:2] for code in record.get("langs") or []]
        wanted = self.cfg.params.get("languages") or []
        followed = did in (self.cfg.params.get("accounts") or [])
        if not followed:
            if wanted and languages and not set(languages) & set(wanted):
                return None
            if record.get("reply") or len(text) < 60:  # conversations say little out of context
                return None
            pattern = self.pattern or keyword_pattern(self.cfg.params.get("keywords") or [])
            if pattern is None or not pattern.search(_fold(text)):
                return None
        moment = datetime.fromtimestamp(message["time_us"] / 1e6, UTC)
        return {
            "url": f"https://bsky.app/profile/{did}/post/{rkey}",
            "title": headline(text),
            "text": text,
            # The author sets `createdAt` freely: the network's time is the reliable one.
            "published_at": moment,
            "language": languages[0] if languages else None,
            "metadata": {
                "nature": NATURE,
                "network": "bluesky",
                "author": did,
                "followed_account": followed,
                "declared_at": record.get("createdAt"),
            },
        }


# --- Telegram -------------------------------------------------------------------------------


class TelegramConnector(Connector):
    """Reads `t.me/s/<channel>`, the page Telegram itself publishes for its public channels.

    `params.mode: telethon` is reserved for the official API: it needs an account's keys and
    stays off (`auth_type: api_key`) until they are configured."""

    kind = "telegram"
    channel = "telegram"

    @classmethod
    def validate_config(cls, cfg: SourceConfig) -> None:
        name = str(cfg.params.get("channel") or "")
        if not _CHANNEL.fullmatch(name):
            raise ValueError(f"source {cfg.id!r} (telegram) needs `params.channel`")
        if cfg.params.get("mode") == "telethon" and cfg.auth_type != "api_key":
            raise ValueError(f"source {cfg.id!r}: the telethon mode needs auth_type api_key")

    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        if self.cfg.params.get("mode") == "telethon":
            raise NotImplementedError("telethon mode is prepared, not enabled: see D61")
        name = self.cfg.params["channel"]
        url = f"https://t.me/s/{name}"
        if not self.ctx.robots.allowed(url):
            raise RobotsDisallowed(url)
        response = self.ctx.get(url, follow_redirects=False)
        if response.status_code in (301, 302):
            raise ValueError(f"channel {name} has no public preview")
        response.raise_for_status()
        raw_ref, sha = self.ctx.store_raw(self.cfg.id, response.content, "text/html", ".html")
        for post in parse_channel(response.text, name)[-self.cfg.max_items :]:
            if since and post["published_at"] < since:
                continue
            yield self.item(raw_ref=raw_ref, sha256=sha, robots_allowed=True, **post)


def parse_channel(page: str, name: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(page, "lxml")
    out = []
    for message in soup.select(".tgme_widget_message[data-post]"):
        body = message.select_one(".tgme_widget_message_text")
        stamp = message.select_one(".tgme_widget_message_date time[datetime]")
        post = str(message["data-post"])
        if body is None or stamp is None or post.split("/")[0].lower() != name.lower():
            continue  # media without text: nothing is kept
        for tag in body.find_all("br"):
            tag.replace_with("\n")
        text = body.get_text().strip()
        if len(text) < 20:
            continue
        origin = message.select_one(".tgme_widget_message_forwarded_from_name")
        out.append(
            {
                "url": f"https://t.me/{post}",
                "title": headline(text),
                "text": text,
                "published_at": datetime.fromisoformat(str(stamp["datetime"])),
                "metadata": {
                    "nature": NATURE,
                    "network": "telegram",
                    "author": name,
                    "forwarded_from": origin.get_text(strip=True) if origin else None,
                },
            }
        )
    return out
