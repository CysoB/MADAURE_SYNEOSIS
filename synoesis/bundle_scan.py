"""Check that no secret reached the front's production bundle (`frontend/.next/`).

Looks for secret-shaped patterns and for the actual values of the secret variables of `.env`
(only the variable names are ever printed)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PATTERNS: dict[str, re.Pattern[str]] = {
    "groq_key": re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    "hf_token": re.compile(r"hf_[A-Za-z0-9]{30,}"),
    "kill_the_newsletter_feed": re.compile(r"kill-the-newsletter\.com/feeds/[a-z0-9]{8,}"),
    "ntfy_topic": re.compile(r"ntfy\.sh/synoesis-[A-Za-z0-9_-]{8,}"),
}
SECRET_NAME = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|TOPIC|FEEDS)$")
TEXT_SUFFIXES = {".js", ".mjs", ".cjs", ".json", ".html", ".map", ".txt", ".css", ".rsc"}


@dataclass(frozen=True)
class Finding:
    path: str
    what: str  # pattern name or variable name, never the value


def secret_values(env_file: Path) -> dict[str, list[str]]:
    """Secret variable name -> values worth searching (long enough not to match by chance)."""
    found: dict[str, list[str]] = {}
    if not env_file.exists():
        return found
    for line in env_file.read_text(encoding="utf-8").splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.split(" #", 1)[0].strip().strip("'\"")
        if not sep or name.startswith("#") or not SECRET_NAME.search(name):
            continue
        values = [v.strip() for v in value.split(",") if len(v.strip()) >= 12]
        if values:
            found[name] = values
    return found


def scan(root: Path, secrets: dict[str, list[str]]) -> list[Finding]:
    findings: list[Finding] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES or "cache" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = str(path.relative_to(root))
        findings += [Finding(rel, n) for n, p in PATTERNS.items() if p.search(text)]
        findings += [Finding(rel, n) for n, vals in secrets.items() if any(v in text for v in vals)]
    return findings
