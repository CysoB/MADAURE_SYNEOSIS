"""`synoesis doctor`: is each credential present, and does the cheapest call with it succeed?

Never prints a value: only the variable name, OK / KO (HTTP code or error class) / absente.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass

import httpx
import typer
from rich.console import Console
from rich.table import Table

from synoesis.core.config import Settings, get_settings

console = Console()

OK, KO, ABSENT = "OK", "KO", "absente"


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str = ""


def _http_detail(response: httpx.Response) -> str:
    return f"HTTP {response.status_code}"


def _error(exc: BaseException) -> str:
    # Exception messages can embed URLs (feed tokens, topics): keep only the class name.
    return type(exc).__name__


def check_groq(s: Settings, client: httpx.Client) -> Check:
    key = s.groq_api_key.get_secret_value()
    if not key:
        return Check("GROQ_API_KEY", ABSENT)
    r = client.get(
        "https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"}
    )
    models = {m["id"] for m in r.json().get("data", [])} if r.status_code == 200 else set()
    missing = [m for m in (s.llm_model_light, s.llm_model_heavy) if m not in models]
    if r.status_code != 200:
        return Check("GROQ_API_KEY", KO, _http_detail(r))
    return Check(
        "GROQ_API_KEY", KO if missing else OK, f"modèles manquants: {missing}" if missing else ""
    )


def check_hf(s: Settings, client: httpx.Client) -> Check:
    token = s.hf_token.get_secret_value()
    if not token:
        return Check("HF_TOKEN", ABSENT, "Prompt Guard désactivé, regex seules")
    r = client.head(
        f"https://huggingface.co/{s.prompt_guard_model}/resolve/main/config.json",
        headers={"Authorization": f"Bearer {token}"},
        follow_redirects=True,
    )
    detail = "accès au modèle accordé" if r.status_code == 200 else "licence non acceptée ?"
    return Check("HF_TOKEN", OK if r.status_code == 200 else KO, f"{_http_detail(r)}, {detail}")


def check_opensky(s: Settings, client: httpx.Client) -> Check:
    secret = s.opensky_client_secret.get_secret_value()
    if not (s.opensky_client_id and secret):
        return Check("OPENSKY_CLIENT_ID/SECRET", ABSENT)
    r = client.post(
        s.opensky_token_url,
        data={
            "grant_type": "client_credentials",
            "client_id": s.opensky_client_id,
            "client_secret": secret,
        },
    )
    ok = r.status_code == 200 and "access_token" in r.json()
    return Check("OPENSKY_CLIENT_ID/SECRET", OK if ok else KO, _http_detail(r))


def check_aisstream(s: Settings, _: httpx.Client) -> Check:
    key = s.aisstream_api_key.get_secret_value()
    if not key:
        return Check("AISSTREAM_API_KEY", ABSENT, "connecteur navires désactivé")

    async def probe() -> str:
        import websockets

        async with websockets.connect(s.aisstream_url, open_timeout=10) as ws:
            await ws.send(
                json.dumps({"APIKey": key, "BoundingBoxes": [[[12.0, 42.0], [13.5, 44.0]]]})
            )
            message = await asyncio.wait_for(ws.recv(), timeout=20)
            return "error" if "error" in str(message).lower() else "message reçu"

    try:
        detail = asyncio.run(probe())
    except TimeoutError:
        return Check("AISSTREAM_API_KEY", OK, "WebSocket ouvert, aucun message en 20 s")
    return Check("AISSTREAM_API_KEY", KO if detail == "error" else OK, detail)


def check_newsletters(s: Settings, client: httpx.Client) -> list[Check]:
    feeds = [f.strip() for f in s.newsletter_feeds.split(",") if f.strip()]
    if not feeds:
        return [Check("NEWSLETTER_FEEDS", ABSENT)]
    out = []
    for i, url in enumerate(feeds, 1):
        r = client.get(url)
        ok = r.status_code == 200 and b"<feed" in r.content[:2000]
        out.append(Check(f"NEWSLETTER_FEEDS[{i}]", OK if ok else KO, _http_detail(r)))
    return out


def check_ntfy(s: Settings, client: httpx.Client, notify: bool) -> Check:
    topic = s.ntfy_topic.get_secret_value()
    if not topic:
        return Check("NTFY_TOPIC", ABSENT)
    if not notify:
        return Check("NTFY_TOPIC", OK, "définie (--notify pour envoyer un test)")
    r = client.post(
        f"{s.ntfy_base_url}/{topic}",
        content="Notification de test envoyée par synoesis doctor.".encode(),
        headers={"Title": "SYNOESIS - test", "Tags": "satellite", "Priority": "default"},
    )
    return Check("NTFY_TOPIC", OK if r.status_code == 200 else KO, _http_detail(r))


def check_local(s: Settings) -> list[Check]:
    out = [
        Check(
            "AGENT_HMAC_KEY",
            OK if len(s.agent_hmac_key.get_secret_value()) >= 32 else ABSENT,
        ),
        Check(
            "LLM_PROVIDER",
            OK if s.llm_provider != "fake" else KO,
            s.llm_provider if s.llm_provider != "fake" else "fake refusé hors base de test",
        ),
    ]
    return out


def run_checks(s: Settings, notify: bool = False) -> list[Check]:
    checks: list[Check] = check_local(s)
    remote: list[Callable[[Settings, httpx.Client], Check]] = [
        check_groq,
        check_hf,
        check_opensky,
        check_aisstream,
    ]
    with httpx.Client(timeout=20, headers={"User-Agent": s.user_agent}) as client:
        for fn in remote:
            try:
                checks.append(fn(s, client))
            except Exception as exc:  # report and keep checking the others
                checks.append(Check(fn.__name__.removeprefix("check_").upper(), KO, _error(exc)))
        for fn2 in (lambda: check_newsletters(s, client), lambda: [check_ntfy(s, client, notify)]):
            try:
                checks.extend(fn2())
            except Exception as exc:
                checks.append(Check("NEWSLETTER/NTFY", KO, _error(exc)))
    return checks


def doctor(
    notify: bool = typer.Option(False, help="Also send a test notification through ntfy"),
) -> None:
    """Check every credential with the cheapest possible call (values are never shown)."""
    checks = run_checks(get_settings(), notify)
    table = Table(title="synoesis doctor")
    for col in ("variable", "statut", "détail"):
        table.add_column(col)
    colors = {OK: "green", KO: "red", ABSENT: "yellow"}
    for c in checks:
        table.add_row(c.name, f"[{colors[c.status]}]{c.status}[/]", c.detail)
    console.print(table)
    if any(c.status == KO for c in checks):
        raise typer.Exit(1)
