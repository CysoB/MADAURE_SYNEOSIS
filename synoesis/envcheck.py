"""Every variable of `.env`: present, absent or invalid. A value is never returned, logged or
written anywhere: only its state, and the class of the error when its test call failed."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx

from synoesis import doctor
from synoesis.core.config import Settings

State = Literal["présente", "absente", "invalide"]
RESULTS = Path("var/env_check.json")
EXAMPLES = ("change-me", "synoesis-secret", "0000000000")
Test = Callable[[Settings, httpx.Client], str | None]  # None: valid, else what went wrong


@dataclass(frozen=True)
class Variable:
    name: str
    use: str
    where: str
    limits: str
    test: Test | None = None
    secret_local: bool = False
    note: str = ""


@dataclass(frozen=True)
class Result:
    name: str
    state: State
    use: str
    where: str
    limits: str
    detail: str
    tested: bool


def _value(settings: Settings, name: str) -> str:
    field = {
        "IMAP_APP_PASSWORD": "imap_password", "POSTGRES_PASSWORD": "database_url",
        "SYNOESIS_RO_PASSWORD": "database_url_readonly",
    }.get(name, name.lower())  # fmt: skip
    value = getattr(settings, field, "")
    text = value.get_secret_value() if hasattr(value, "get_secret_value") else value
    if name in ("POSTGRES_PASSWORD", "SYNOESIS_RO_PASSWORD"):
        from sqlalchemy.engine import make_url

        return str(make_url(str(text)).password or "")
    return "" if text in (None, False) else str(text)


def _status(response: httpx.Response) -> str | None:
    return None if response.status_code == 200 else f"HTTP {response.status_code}"


def _from_doctor(check: Callable[[Settings, httpx.Client], doctor.Check]) -> Test:
    def test(s: Settings, client: httpx.Client) -> str | None:
        found = check(s, client)
        return None if found.status == doctor.OK else found.detail or "refusée"

    return test


def _bearer(url: str, field: str) -> Test:
    def test(s: Settings, client: httpx.Client) -> str | None:
        key = getattr(s, field).get_secret_value()
        return _status(client.get(url, headers={"Authorization": f"Bearer {key}"}))

    return test


def _ucdp(s: Settings, client: httpx.Client) -> str | None:
    key = s.ucdp_access_token.get_secret_value()
    url = "https://ucdpapi.pcr.uu.se/api/gedevents/25.1"
    return _status(client.get(url, params={"pagesize": 1}, headers={"x-ucdp-access-token": key}))


def _reliefweb(s: Settings, client: httpx.Client) -> str | None:
    params: dict[str, str | int] = {"appname": s.reliefweb_appname, "limit": 1}
    return _status(client.get("https://api.reliefweb.int/v2/reports", params=params))


def _firms(s: Settings, client: httpx.Client) -> str | None:
    r = client.get(
        "https://firms.modaps.eosdis.nasa.gov/mapserver/mapkey_status/",
        params={"MAP_KEY": s.firms_map_key.get_secret_value()},
    )
    return _status(r) or (None if "transaction_limit" in r.text else "clé refusée")


def _copernicus(s: Settings, client: httpx.Client) -> str | None:
    r = client.post(
        "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token",
        data={
            "grant_type": "client_credentials", "client_id": s.copernicus_client_id,
            "client_secret": s.copernicus_client_secret.get_secret_value(),
        },
    )  # fmt: skip
    return _status(r)


def _imap(s: Settings, _: httpx.Client) -> str | None:
    if not (s.imap_user and s.imap_password.get_secret_value()):
        return "IMAP_USER et IMAP_APP_PASSWORD vont ensemble"
    from synoesis.ingest.connectors.imap_newsletter import IMAPMailbox

    IMAPMailbox(s.imap_host, s.imap_user, s.imap_password.get_secret_value()).close()
    return None


def _database(readonly: bool) -> Test:
    def test(s: Settings, _: httpx.Client) -> str | None:
        from sqlalchemy import text

        from synoesis.core.db import session_scope

        with session_scope(readonly=readonly) as session:
            session.execute(text("SELECT 1"))
        return None

    return test


def _minio(s: Settings, _: httpx.Client) -> str | None:
    from synoesis.core.storage import MinioObjectStore

    MinioObjectStore(s).exists("env-check")
    return None


GROQ = _from_doctor(doctor.check_groq)
OPENSKY = _from_doctor(doctor.check_opensky)
NOT_FREE = "gratuit"
VARIABLES = (
    Variable("GROQ_API_KEY", "Modèles de langue (réponses, investigations, extraction)", "console.groq.com/keys", "gratuit, quota par modèle et par jour", GROQ),
    Variable("CEREBRAS_API_KEY", "Modèle de langue de secours", "cloud.cerebras.ai", "gratuit, quota par jour", _bearer("https://api.cerebras.ai/v1/models", "cerebras_api_key")),
    Variable("GEMINI_API_KEY", "Modèle de langue de secours", "aistudio.google.com/apikey", "gratuit ; les textes envoyés peuvent servir à l'entraînement", _bearer("https://generativelanguage.googleapis.com/v1beta/openai/models", "gemini_api_key")),
    Variable("OPENROUTER_API_KEY", "Modèle de langue de secours", "openrouter.ai/keys", "gratuit sur les modèles « :free », 50 requêtes par jour", _bearer("https://openrouter.ai/api/v1/key", "openrouter_api_key")),
    Variable("HF_TOKEN", "Téléchargement de Prompt Guard 2 (licence à accepter)", "huggingface.co/settings/tokens", "gratuit", _from_doctor(doctor.check_hf)),
    Variable("UCDP_ACCESS_TOKEN", "API des événements UCDP ; sans elle, fichiers mensuels publics", "ucdp.uu.se/apidocs", "gratuit sur demande", _ucdp),
    Variable("RELIEFWEB_APPNAME", "Rapports humanitaires ReliefWeb", "apidoc.reliefweb.int", "gratuit, nom à faire approuver, 1000 appels par jour", _reliefweb),
    Variable("FIRMS_MAP_KEY", "Feux actifs (NASA) ; sans elle, fichiers publics de 24 h", "firms.modaps.eosdis.nasa.gov/api/map_key", "gratuit, 5000 transactions par 10 minutes", _firms),
    Variable("COPERNICUS_CLIENT_ID", "Images Sentinel à la demande", "dataspace.copernicus.eu", "gratuit, quota mensuel", _copernicus),
    Variable("COPERNICUS_CLIENT_SECRET", "Va avec COPERNICUS_CLIENT_ID", "dataspace.copernicus.eu", "gratuit, quota mensuel", _copernicus),
    Variable("OPENSKY_CLIENT_ID", "Positions des avions", "opensky-network.org (compte, API client)", "gratuit, 4000 crédits par jour", OPENSKY),
    Variable("OPENSKY_CLIENT_SECRET", "Va avec OPENSKY_CLIENT_ID", "opensky-network.org (compte, API client)", "gratuit, 4000 crédits par jour", OPENSKY),
    Variable("AISSTREAM_API_KEY", "Positions des navires", "aisstream.io", "gratuit", _from_doctor(doctor.check_aisstream)),
    Variable("IMAP_USER", "Boîte dédiée aux lettres d'information, en lecture seule", "compte de messagerie dédié", "gratuit", _imap),
    Variable("IMAP_APP_PASSWORD", "Mot de passe d'application de cette boîte", "myaccount.google.com/apppasswords", "gratuit", _imap),
    Variable("MCP_TOKEN", "Jeton du serveur MCP local en lecture seule", "python -m synoesis.ops gen-secrets", "local", secret_local=True),
    Variable("AGENT_HMAC_KEY", "Signature des échanges entre agents", "python -m synoesis.ops gen-secrets", "local", secret_local=True),
    Variable("NTFY_ENABLED", "Accord explicite pour l'envoi d'alertes sur le téléphone", "à mettre à true", "gratuit"),
    Variable("NTFY_TOPIC", "Canal privé des alertes, à garder secret", "nom long choisi au hasard, ntfy.sh", "gratuit, 250 messages par jour"),
    Variable("TELEGRAM_API_ID", "Non utilisée : aperçu public t.me/s/ seulement", "aucune démarche", "—", note="laissée inactive volontairement"),
    Variable("TELEGRAM_API_HASH", "Non utilisée : aperçu public t.me/s/ seulement", "aucune démarche", "—", note="laissée inactive volontairement"),
    Variable("CONTACT_EMAIL", "Adresse donnée aux sites avec l'agent de collecte", "au choix", "—"),
    Variable("POSTGRES_PASSWORD", "Base de données locale", "python -m synoesis.ops gen-secrets", "local", _database(False), True),
    Variable("SYNOESIS_RO_PASSWORD", "Compte de lecture de la base locale", "python -m synoesis.ops gen-secrets", "local", _database(True), True),
    Variable("MINIO_SECRET_KEY", "Stockage local des données brutes", "python -m synoesis.ops gen-secrets", "local", _minio, True),
)  # fmt: skip


def check(settings: Settings, client: httpx.Client, variable: Variable) -> Result:
    value = _value(settings, variable.name)
    detail, state, tested = variable.note, "présente", False
    if not value:
        state = "absente"
    elif variable.secret_local and any(e in value for e in EXAMPLES):
        state, detail = "invalide", "valeur d'exemple, à remplacer"
    elif variable.secret_local and variable.test is None and len(value) < 32:
        state, detail = "invalide", "moins de 32 caractères"
    elif variable.test is not None:
        tested = True
        try:
            problem = variable.test(settings, client)
        except Exception as exc:
            # The message of an exception may hold an address with the key in it.
            problem = type(exc).__name__
        if problem:
            state, detail = "invalide", problem
    return Result(
        variable.name, state, variable.use, variable.where, variable.limits,  # type: ignore[arg-type]
        detail, tested,
    )  # fmt: skip


def run(settings: Settings, save: Path | None = RESULTS) -> list[Result]:
    import logging
    from concurrent.futures import ThreadPoolExecutor

    for name in ("httpx", "httpcore", "websockets"):  # their INFO lines show whole addresses
        logging.getLogger(name).setLevel(logging.WARNING)
    with (
        httpx.Client(timeout=20, headers={"User-Agent": settings.user_agent}) as client,
        ThreadPoolExecutor(8) as pool,
    ):
        results = list(pool.map(lambda v: check(settings, client, v), VARIABLES))
    if save is not None:
        save.parent.mkdir(parents=True, exist_ok=True)
        body = {"at": datetime.now(UTC).isoformat(), "variables": [asdict(r) for r in results]}
        save.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    return results


# --- secrets that never leave this machine ------------------------------------------------------

LOCAL = ("MCP_TOKEN", "AGENT_HMAC_KEY", "POSTGRES_PASSWORD", "SYNOESIS_RO_PASSWORD", "MINIO_SECRET_KEY")  # fmt: skip
IN_DATABASE = ("POSTGRES_PASSWORD", "SYNOESIS_RO_PASSWORD")


def generate(
    path: Path, replace_examples: bool = False, database_exists: bool = True
) -> dict[str, str]:
    """Fill the empty local secrets of `.env`; returns what was done, never a value.

    A password already in use is not touched. `replace_examples` also changes the values copied
    from `.env.example`, everywhere they appear; those of an existing database stay, because
    only the database itself can change them."""
    text = path.read_bytes().decode("utf-8")
    end = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    done = {}
    for name in LOCAL:
        found = [i for i, line in enumerate(lines) if line.startswith(f"{name}=")]
        value = lines[found[-1]].split("=", 1)[1].strip().strip("\"'") if found else ""
        example = any(e in value for e in EXAMPLES)
        if value and not example:
            done[name] = "déjà définie, gardée"
        elif database_exists and name in IN_DATABASE:
            done[name] = "à changer dans la base d'abord (voir docs/RUNBOOK.md)"
        elif value and not replace_examples:
            done[name] = "valeur d'exemple gardée (--replace-examples pour la changer)"
        else:
            new = secrets.token_urlsafe(36)
            if value:  # the same password also sits in DATABASE_URL
                lines = [line.replace(value, new) for line in lines]
            elif found:
                lines[found[-1]] = f"{name}={new}"
            else:
                lines.append(f"{name}={new}")
            done[name] = "générée"
    if "générée" in done.values():
        partial = path.with_name(".env.partial")
        partial.write_bytes((end.join(lines) + end).encode("utf-8"))
        partial.replace(path)
    return done
