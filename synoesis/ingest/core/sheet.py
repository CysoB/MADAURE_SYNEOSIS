"""Registry sheet of a source: who runs it, under which licence and quota, with which secret.

Facts shared by every source of one kind live here once; an entry may override any of
them. `missing` is the gate: a source with an incomplete sheet never runs."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from synoesis.core.config import Settings
from synoesis.ingest.core.models import SourceConfig

# A feed is polled at most twice an hour; the rest of the quota covers retries.
_FEED = {"auth_type": "none", "quota_value": 200, "quota_period": "day", "source_kind": "média"}

KIND_FACTS: dict[str, dict[str, Any]] = {
    "bluesky": {
        "connector_type": "websocket",
        "auth_type": "none",
        "quota_value": 100,
        "quota_period": "day",
        "source_kind": "réseau social",
        "endpoint": "wss://jetstream2.us-east.bsky.network/subscribe",
        "terms_url": "https://bsky.social/about/support/tos",
    },
    "telegram": {
        "connector_type": "html_scrape",
        "auth_type": "none",
        "quota_value": 100,
        "quota_period": "day",
        "source_kind": "réseau social",
        "endpoint": "https://t.me/s/",
        "terms_url": "https://telegram.org/tos",
    },
    "rss": {"connector_type": "rss_sitemap", **_FEED},
    "sitemap": {"connector_type": "rss_sitemap", **_FEED},
    "google_news": {
        "connector_type": "rss_sitemap",
        **_FEED,
        "endpoint": "https://news.google.com/rss/search",
        "terms_url": "https://policies.google.com/terms",
    },
    "newsletter_feed": {
        "connector_type": "rss_sitemap",
        **_FEED,
        # The real feed address is semi-private: it stays in the local configuration.
        "endpoint": "https://kill-the-newsletter.com",
        "terms_url": "https://kill-the-newsletter.com",
    },
    "imap_newsletter": {
        "connector_type": "imap",
        "auth_type": "password",
        "secret_ref": "IMAP_PASSWORD",
        "quota_value": 200,
        "quota_period": "day",
        "source_kind": "média",
        "endpoint": "imap://",
        "terms_url": "https://policies.google.com/terms",
    },
    "listing": {"connector_type": "html_scrape", **_FEED},
    "scrape": {
        "connector_type": "html_scrape",
        "auth_type": "none",
        "quota_value": 200,
        "quota_period": "day",
        "source_kind": "média",
    },
    "manual": {
        "connector_type": "html_scrape",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "média",
        "endpoint": "manual",
        "terms_url": "manual",
    },
    "gdelt": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://api.gdeltproject.org/api/v2/doc/doc",
        "terms_url": "https://www.gdeltproject.org/about.html#termsofuse",
    },
    "reliefweb": {
        "connector_type": "rest_api",
        "auth_type": "appname",
        "secret_ref": "RELIEFWEB_APPNAME",
        "quota_value": 1000,
        "quota_period": "day",
        "source_kind": "ONG",
        "endpoint": "https://api.reliefweb.int/v2/reports",
        "terms_url": "https://reliefweb.int/terms-conditions",
    },
    "gdacs": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "officiel",
        "endpoint": "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH",
        "terms_url": "https://www.gdacs.org/About/termofuse.aspx",
    },
    "emsc": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 1000,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://www.seismicportal.eu/fdsnws/event/1/query",
        "terms_url": "https://www.seismicportal.eu",
    },
    "eonet": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://eonet.gsfc.nasa.gov/api/v3/events",
        "terms_url": "https://eonet.gsfc.nasa.gov",
    },
    "usgs": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary",
        "terms_url": "https://www.usgs.gov/policies-and-notices",
    },
    "firms": {
        "connector_type": "bulk_file",
        "auth_type": "api_key",
        "secret_ref": "FIRMS_MAP_KEY",
        "quota_value": 5000,
        "quota_period": "10min",
        "source_kind": "capteur",
        "endpoint": "https://firms.modaps.eosdis.nasa.gov",
        "terms_url": "https://firms.modaps.eosdis.nasa.gov",
    },
    "ucdp": {
        "connector_type": "bulk_file",
        "auth_type": "token_header",
        "secret_ref": "UCDP_ACCESS_TOKEN",
        "quota_value": 5000,
        "quota_period": "day",
        "source_kind": "officiel",
        "endpoint": "https://ucdp.uu.se/downloads/candidateged",
        "terms_url": "https://ucdp.uu.se/downloads/",
    },
    "opensky": {
        "connector_type": "rest_api",
        "auth_type": "oauth2_client_credentials",
        "secret_ref": "OPENSKY_CLIENT_SECRET",
        "quota_value": 4000,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://opensky-network.org/api",
        "terms_url": "https://opensky-network.org/about/terms-of-use",
    },
    "aisstream": {
        "connector_type": "websocket",
        "auth_type": "api_key",
        "secret_ref": "AISSTREAM_API_KEY",
        "quota_value": 200,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "wss://stream.aisstream.io/v0/stream",
        "terms_url": "https://aisstream.io",
    },
    "ioda": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 2000,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://api.ioda.inetintel.cc.gatech.edu/v2",
        "terms_url": "https://ioda.inetintel.cc.gatech.edu",
    },
    "portwatch": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "officiel",
        "endpoint": "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services",
        "terms_url": "https://portwatch.imf.org",
    },
    "views": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 200,
        "quota_period": "day",
        "source_kind": "officiel",
        "endpoint": "https://api.viewsforecasting.org",
        "terms_url": "https://viewsforecasting.org/data/",
    },
    "gdelt_files": {
        "connector_type": "bulk_file",
        "auth_type": "none",
        "quota_value": 1000,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://data.gdeltproject.org/gdeltv2",
        "terms_url": "https://www.gdeltproject.org/about.html#termsofuse",
    },
    "gdelt_volume": {
        "connector_type": "rest_api",
        "auth_type": "none",
        "quota_value": 500,
        "quota_period": "day",
        "source_kind": "capteur",
        "endpoint": "https://api.gdeltproject.org/api/v2/doc/doc",
        "terms_url": "https://www.gdeltproject.org/about.html#termsofuse",
    },
}
# Signal collectors write time series, not documents: the signals cycle runs them.
SIGNAL_KINDS = frozenset({"opensky", "aisstream", "ioda", "portwatch", "gdelt_volume", "views"})
# These still work without their secret, with fewer features.
KEYLESS_KINDS = frozenset({"firms", "ucdp"})
# Media-monitoring signal: which outlets talk about a place, never evidence of a fact.
NOT_EVIDENCE_KINDS = frozenset({"gdelt", "gdelt_files", "gdelt_volume"})
# A post is a claim by its author: it never counts as one more independent origin.
SOCIAL_KINDS = frozenset({"bluesky", "telegram"})
# Published once a month: asking once a day is enough.
DAILY_KINDS = frozenset({"views", "portwatch"})

# `country` may stay empty: the source is then international.
MANDATORY = (
    "connector_type",
    "endpoint",
    "license",
    "terms_url",
    "quota_value",
    "quota_period",
    "auth_type",
    "rights_policy",
    "language",
    "source_kind",
    "reliability",
)


def complete(cfg: SourceConfig) -> SourceConfig:
    """Fill the sheet of an entry from its own channel parameters and from its kind."""
    known = dict(KIND_FACTS.get(cfg.kind, {}))
    url = cfg.url or next(iter(cfg.urls), None)
    if url is not None and cfg.kind != "newsletter_feed":
        known["endpoint"] = str(url)
        parts = urlsplit(str(url))
        # Publishers link their terms from the home page.
        known["terms_url"] = f"{parts.scheme}://{parts.netloc}/"
    known["rights_policy"] = "full_text" if cfg.fulltext == "allowed" else "excerpt_link"
    update = {k: v for k, v in known.items() if getattr(cfg, k) is None}
    return cfg.model_copy(update=update) if update else cfg


def missing(cfg: SourceConfig) -> list[str]:
    absent = [name for name in MANDATORY if getattr(cfg, name) in (None, "", "unknown")]
    if cfg.auth_type not in (None, "none") and not cfg.secret_ref:
        absent.append("secret_ref")
    return absent


def secret_value(cfg: SourceConfig, settings: Settings) -> str:
    """Value of the secret an entry refers to by name ("" when it is not configured)."""
    if not cfg.secret_ref:
        return ""
    value = getattr(settings, cfg.secret_ref.lower(), "")
    return value.get_secret_value() if hasattr(value, "get_secret_value") else str(value or "")


def blocked_reason(cfg: SourceConfig, settings: Settings) -> str | None:
    """Why a source must not run now (None: it may)."""
    if not cfg.enabled:
        return cfg.disabled_reason or "disabled_by_decision"
    if absent := missing(cfg):
        return f"incomplete_sheet: {', '.join(absent)}"
    needs_secret = cfg.auth_type not in (None, "none") and cfg.kind not in KEYLESS_KINDS
    if needs_secret and not secret_value(cfg, settings):
        return "disabled_missing_credentials"
    return None
