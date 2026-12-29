"""Application settings, loaded from environment variables (and `.env`)."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    # --- Storage -----------------------------------------------------------------
    database_url: str = "postgresql+psycopg://synoesis:synoesis@localhost:25432/synoesis"
    # Agents only ever get this read-only role.
    database_url_readonly: str = (
        "postgresql+psycopg://synoesis_reader:synoesis_reader@localhost:25432/synoesis"
    )
    redis_url: str = "redis://localhost:26379/0"
    minio_endpoint: str = "localhost:29000"
    minio_access_key: str = "synoesis"
    minio_secret_key: SecretStr = SecretStr("synoesis-secret")
    minio_secure: bool = False
    minio_bucket: str = "synoesis"
    weaviate_host: str = "localhost"
    weaviate_http_port: int = 28080
    weaviate_grpc_port: int = 25051
    weaviate_collection: str = "SynoesisChunk"

    # --- Ingestion ---------------------------------------------------------------
    sources_dir: Path = PACKAGE_DIR / "ingest" / "sources"
    user_agent: str = "SynoesisBot/0.1 (+https://github.com/; non-commercial research prototype)"
    contact_email: str = ""  # optional, added to the Wikidata User-Agent
    http_timeout_s: float = 20.0
    http_connect_timeout_s: float = 8.0
    http_retries: int = 2
    gdelt_min_interval_s: float = Field(
        6.0, validation_alias=AliasChoices("GDELT_MIN_INTERVAL_SECONDS", "GDELT_MIN_INTERVAL_S")
    )
    degrade_after_failures: int = 3
    # Share of a source's registry quota that may be used before stopping cleanly.
    quota_safety_ratio: float = Field(default=0.95, gt=0, le=1)
    # Also apply robots.txt to feeds (pages are always checked). The decision is recorded.
    robots_enforce_feeds: bool = True
    domain_min_interval_s: float = 2.0
    robots_cache_ttl_s: int = 6 * 3600
    imap_host: str = "imap.gmail.com"
    imap_user: str = ""
    telegram_api_id: str = ""
    telegram_api_hash: SecretStr = SecretStr("")
    imap_password: SecretStr = Field(
        SecretStr(""), validation_alias=AliasChoices("IMAP_APP_PASSWORD", "IMAP_PASSWORD")
    )
    reliefweb_appname: str = ""
    ucdp_access_token: SecretStr = SecretStr("")  # optional: public CSV files are used without it
    firms_map_key: SecretStr = SecretStr("")  # optional: public 24 h files are used without it

    # --- Processing --------------------------------------------------------------
    embedding_backend: Literal["sentence_transformers", "hashing"] = "sentence_transformers"
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_batch_size: int = 16
    # One program holds the local models (embeddings, reranker, NLI, entities). Without it, or
    # with an empty address, each program loads its own copy.
    model_service_url: str = "http://127.0.0.1:28010"
    model_service_host: str = "127.0.0.1"
    model_service_port: int = 28010
    model_service_max_mb: int = 1000  # over it, the model unused for longest is freed
    model_service_idle_s: float = 300.0
    model_threads: int = 4
    # A heavy task does not start under this amount of available memory (0: never checked).
    heavy_min_available_mb: int = 1500
    # What a task was measured to add once the shared models are loaded, and a margin.
    heavy_needs_mb: dict[str, int] = {
        "collecte": 400, "enrich": 700, "translate": 1000, "backup": 300, "novelty": 700,
        "daily brief": 700, "investigation": 900, "bench": 900, "monthly forecast": 700,
        "forecast": 700, "relocate": 400, "reindex": 900,
    }  # fmt: skip

    # --- Freshness (B3): changes of the sources, and how old a data may be ---------
    changes_interval_s: int = 5
    # Recent articles in use read again at their source, per run of ten minutes (0: never).
    recheck_per_run: int = 40
    # Minutes between publication and collection that a family of sources should not pass.
    freshness_targets_min: dict[str, int] = Field(
        default_factory=lambda: {
            "capteur": 10,
            "agence": 30,
            "média": 30,
            "officiel": 60,
            "ONG": 120,
            "réseau social": 15,
            "conflits (UCDP)": 45_000,
            "référence": 11_000,
        }
    )

    # Agencies read every half hour and busy outlets every hour, whatever their sheet says less.
    freshness_schedule: bool = True

    @property
    def contact(self) -> str:
        """Address given to the sites, or nothing: a value of example is not a contact (D106)."""
        value = self.contact_email.strip()
        return "" if "change-me" in value else value

    def heavy_need(self, task: str) -> int:
        """Available memory a task waits for. The setting above is the most it asks."""
        return min(self.heavy_min_available_mb, self.heavy_needs_mb.get(task, 10**6))

    prompt_guard_enabled: bool = True
    prompt_guard_model: str = "meta-llama/Llama-Prompt-Guard-2-86M"
    hf_token: SecretStr = SecretStr("")
    injection_threshold: float = 0.5
    near_dup_threshold: float = 0.5
    wire_dup_threshold: float = 0.25
    dedup_lookback_days: int = 14

    # --- Retrieval / QA ----------------------------------------------------------
    # light: small multilingual cross-encoder (ONNX int8, under 150 MB); heavy: `rerank_model`,
    # also chosen by RERANK_ENABLED=true (2 GB of memory); none: order of the hybrid search.
    reranker: Literal["light", "heavy", "none"] = "light"
    rerank_light_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    rerank_k: int = 10  # measured in v0.7: the order does not improve past 8 to 12 passages
    rerank_tokens: int = 128  # question and start of the passage
    freshness_bonus: float = 0.2  # added to the score of a passage of today, halved in 30 days
    rerank_enabled: bool = False
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    retrieval_k: int = 24
    context_k: int = 8
    max_chunks_per_origin: int = 2
    hybrid_alpha: float = 0.85  # share of the vectors, the rest goes to BM25
    hybrid_alpha_by_language: dict[str, float] = {"fr": 0.65}  # language of the question

    # --- LLM ---------------------------------------------------------------------
    llm_provider: Literal["groq", "openai_compatible", "fake"] = "groq"
    llm_fallback_provider: Literal["openai_compatible", "none"] = "none"
    groq_api_key: SecretStr = SecretStr("")
    llm_model_light: str = Field(
        "openai/gpt-oss-20b", validation_alias=AliasChoices("LLM_MODEL_LIGHT", "GROQ_MODEL_LIGHT")
    )
    llm_model_heavy: str = Field(
        "openai/gpt-oss-120b", validation_alias=AliasChoices("LLM_MODEL_HEAVY", "GROQ_MODEL_LARGE")
    )
    # Second free model of Groq: every model has its own daily quota, so a route that ends on
    # another model doubles what the platform can do in a day.
    llm_model_alt: str = "qwen/qwen3.8-27b"
    # Passed the entry test for short texts only: 2000 tokens a minute. Empty: not used.
    llm_model_short: str = "openai/gpt-oss-safeguard-20b"
    # Task -> models to try in order ("claims", "translate", "t2"...). Empty: `routes()`.
    llm_routes: dict[str, list[str]] = {}
    # Share of a model's daily requests a priority must leave untouched: 1 analyst, 2 briefs,
    # 3 new documents, 4 backlog, 5 background batches.
    llm_reserves: dict[int, float] = {2: 0.05, 3: 0.15, 4: 0.35, 5: 0.5}
    # Short documents sent in one extraction call, and their total length.
    llm_batch_documents: int = Field(default=8, ge=1, le=16)
    llm_batch_chars: int = 9000
    llm_queue_seconds: float = 900.0  # longest run of the background queue
    # Free backup services, silent while their key is empty.
    cerebras_api_key: SecretStr = SecretStr("")
    cerebras_model: str = "gpt-oss-120b"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = "gemini-2.5-flash"
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model: str = "openai/gpt-oss-20b:free"
    llm_daily_token_budget: int = 2_000_000
    llm_max_retries_429: int = 3
    openai_compat_base_url: str = Field(
        "http://localhost:8000/v1",
        validation_alias=AliasChoices("OPENAI_COMPATIBLE_BASE_URL", "OPENAI_COMPAT_BASE_URL"),
    )
    openai_compat_api_key: SecretStr = SecretStr("EMPTY")
    openai_compat_model: str = "openai/gpt-oss-20b"
    t1_max_tokens: int = 8000
    t1_max_calls: int = 2
    t1_max_seconds: float = 45.0
    breaker_failures: int = 3
    breaker_reset_s: float = 60.0

    # --- Enrichment (R4) ----------------------------------------------------------
    ner_backend: Literal["gliner", "none"] = "gliner"
    ner_model: str = "urchade/gliner_multi-v2.1"
    ner_threshold: float = 0.5
    # Precision of the local NER and NLI models (bfloat16 halves their memory on CPU).
    ner_dtype: Literal["float32", "bfloat16"] = "float32"
    nli_backend: Literal["transformers", "none"] = "transformers"
    nli_model: str = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
    # Stricter where the model is weaker (nli_pairs suite): a language absent uses the default.
    contradiction_thresholds: dict[str, float] = {"ar": 0.9, "zh": 0.9, "ko": 0.9}
    contradiction_threshold: float = 0.8
    # Experimental: contradictions of meaning found by the NLI model. Off by default, its
    # precision on real articles is not established (D82). Rules stay on.
    contradiction_nli_enabled: bool = False
    wikidata_enabled: bool = True
    wikidata_min_interval_s: float = 1.0
    wikidata_max_requests_per_run: int = 600
    link_threshold: float = 0.55
    geonames_dir: Path = Path("var/geonames")
    # Bounds of one pass: its size follows what waits and the memory left (`pass_size`).
    docs_per_run_min: int = 60
    claims_docs_per_run: int = 1000
    claims_lookback_days: int = 7
    # Local classifier: under this confidence the language model decides.
    classifier_threshold: float = 0.55
    # Documents the local classifier surely files here are not sent to the extraction model.
    relevance_skip: list[str] = ["sport", "culture"]
    relevance_threshold: float = 0.8
    event_window_hours: int = 48
    event_max_distance_km: float = 300.0
    event_match_threshold: float = 0.45
    related_event_threshold: float = 0.3

    # --- Graph (R5) ------------------------------------------------------------------
    graph_backend: Literal["postgres", "neo4j"] = "postgres"
    graph_max_nodes: int = 300
    neo4j_uri: str = "bolt://localhost:27687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")

    # --- Observability -----------------------------------------------------------
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    worker_metrics_port: int = 9108
    worker_metrics_host: str = "127.0.0.1"
    api_port: int = Field(28000, validation_alias=AliasChoices("API_PORT", "API_HOST_PORT"))
    traces_dir: Path = Path("var/traces")
    traces_max_bytes: int = 20 * 1024 * 1024

    # --- API / UI ----------------------------------------------------------------
    api_base_url: str = "http://localhost:28000"
    cors_origins: list[str] = ["http://localhost:3200", "http://127.0.0.1:3200"]
    allowed_hosts: list[str] = ["127.0.0.1", "localhost", "api", "testserver"]
    api_per_minute: int = 600  # a screen loads up to twenty routes at once
    api_costly_per_minute: int = 30
    api_max_body: int = 1_000_000
    export_max_bytes: int = 20_000_000
    map_h3_threshold: int = 2000
    outbox_poll_interval_s: float = 5.0
    # Worker: incremental enrichment every N seconds (0 disables it).
    enrich_interval_s: float = 120.0
    enrich_seconds: float = 480.0  # longest pass
    llm_queue_interval_s: float = 60.0

    # --- T2 investigations (R6) ------------------------------------------------------
    agent_hmac_key: SecretStr = SecretStr("")
    t2_max_tokens: int = 60_000
    t2_max_calls: int = 14
    t2_max_seconds: float = 240.0
    t2_worker_max_tokens: int = 8_000
    t2_max_workers: int = 4
    # Requests one investigation is expected to need; without them it waits in the queue.
    t2_expected_heavy_calls: int = 2
    t2_expected_light_calls: int = 8
    # The verifier uses another model than the writer (independent critic).
    verifier_model_tier: Literal["light", "heavy"] = "light"
    t1_light_verification: bool = True
    # Below the first value a claim is unsupported, above the second it is settled; the LLM
    # judge decides in between.
    nli_doubt_band: tuple[float, float] = (0.35, 0.7)
    # language -> (entailment, contradiction) thresholds, replacing the upper bound above.
    # Proposed by `python -m synoesis.eval calibrate`; empty: same thresholds everywhere.
    nli_thresholds: dict[str, tuple[float, float]] = {}
    # Compound claims are split into atomic ones; the weakest part decides.
    nli_atomize: bool = True

    # --- Admiralty grading ----------------------------------------------------------------
    # Under this number of claims a source stays F ("cannot be judged").
    reliability_min_claims: int = 20
    reliability_interval_s: float = 6 * 3600.0

    # --- Evaluation bench (python -m synoesis.eval) ------------------------------------------
    # Questions sent to the model by the `abstention` suite (spread over the languages).
    eval_llm_max_items: int = 15
    # The injection battery also questions the real light model (about 22 short calls).
    eval_injection_live: bool = True

    # --- Brief of the day --------------------------------------------------------------------
    brief_window_hours: int = 24
    brief_min_facts: int = 5
    brief_max_facts: int = 8
    brief_interval_s: float = 6 * 3600.0  # scheduled regeneration (0 disables it)

    # Living brief of a watchlist: rebuilt when its events change, at most this often.
    living_brief_debounce_s: float = 3600.0
    living_brief_days: int = 14
    living_brief_max_facts: int = 10

    # --- Backups (var/backups, scheduled by the worker; 0 disables them) -----------------------
    backup_interval_s: float = 24 * 3600.0
    backup_keep: int = 7

    # --- Reference forecasts (VIEWS), shown beside ours and never merged ----------------------
    views_api_url: str = "https://api.viewsforecasting.org"
    views_model: str = "fatalities003"
    views_months: int = 6

    # --- Forecasting (R8) ---------------------------------------------------------------
    ucdp_ged_url: str = "https://ucdp.uu.se/downloads/ged/ged251-csv.zip"
    forecast_min_history_weeks: int = 12
    forecast_config: Path = PACKAGE_DIR / "forecast" / "questions.yaml"

    # --- Watchlists and alerts (R9) -------------------------------------------------------
    # Nothing leaves the machine without this explicit consent, even with a topic.
    ntfy_enabled: bool = False
    ntfy_base_url: str = "https://ntfy.sh"
    ntfy_topic: SecretStr = SecretStr("")
    ntfy_max_per_hour: int = 30
    app_public_url: str = "http://127.0.0.1:3200"
    alert_cooldown_minutes: int = 360
    alert_interval_s: float = 300.0
    surprise_threshold: float = 0.99
    unusual_min_history_days: int = 7
    unusual_min_events: int = 3

    # --- Newsletters (Kill the Newsletter Atom feeds; URLs are semi-private) --------------
    rules_docs_per_run: int = 1500  # most documents read by rules in one pass (no quota)
    translate_seconds: float = 240.0  # local translation: longest batch
    translate_interval_s: int = 600
    translate_threads: int = 4
    translate_min_similarity: float = 0.45  # under it the meaning is taken as lost
    translate_sentences: int = 5  # sentences translated at ingestion, after the title
    translate_on_ingest: bool = True
    translate_max_per_run: int = 15
    classify_max_calls: int = 20
    newsletter_feeds: str = ""
    newsletter_stale_days: int = 14

    # --- Physical signals (R10) -------------------------------------------------------------
    # Positions of aircraft and ships: enough for a trail, never a history of movements.
    signals_raw_retention_hours: int = Field(default=48, ge=1, le=48)
    signals_raw_step_minutes: int = 10  # one position per craft and step, past the first hour
    signals_raw_max_rows: int = 200_000
    novelty_interval_s: int = 6 * 3600  # weak signals, narratives
    copernicus_client_id: str = ""  # Sentinel statistics stay off without both
    copernicus_client_secret: SecretStr = SecretStr("")
    sentinel_requests_per_month: int = 200
    mcp_token: SecretStr = SecretStr("")  # empty: the MCP server refuses to start
    mcp_port: int = 28100
    mcp_calls_per_minute: int = 30
    opensky_client_id: str = ""
    opensky_client_secret: SecretStr = SecretStr("")
    opensky_token_url: str = (
        "https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token"
    )
    opensky_api_url: str = "https://opensky-network.org/api"
    opensky_interval_s: float = 1800.0
    aisstream_api_key: SecretStr = SecretStr("")
    aisstream_url: str = "wss://stream.aisstream.io/v0/stream"
    ais_decimate_s: float = 300.0
    ais_buffer_max: int = 5000
    ioda_api_url: str = "https://api.ioda.inetintel.cc.gatech.edu/v2"
    ioda_interval_s: float = 3600.0
    portwatch_url: str = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services"
    portwatch_interval_s: float = 86400.0

    @field_validator(
        "database_url", "database_url_readonly", "redis_url", "minio_endpoint", "weaviate_host",
        "neo4j_uri",
    )  # fmt: skip
    @classmethod
    def _no_ipv6_detour(cls, value: str) -> str:
        """The containers listen on 127.0.0.1 only. Windows tries `localhost` in IPv6 first and
        waits two seconds for each new connection."""
        return re.sub(r"(^|[@/])localhost(?=$|[:/])", r"\g<1>127.0.0.1", value)

    def routes(self) -> dict[str, list[str]]:
        """Models of each task: those that passed its entry test (`synoesis.eval gate`). The
        heavy one comes last where it is not the first choice."""
        light, alt, heavy = self.llm_model_light, self.llm_model_alt, self.llm_model_heavy
        short = [self.llm_model_short] if self.llm_model_short else []
        return {
            "qa": [light, alt, heavy],
            "claims": [light, alt, heavy],
            "classify": [alt, light, heavy],
            "translate": [alt, light],
            "brief": [*short, alt, light, heavy],
            "narrative": [*short, alt, light],
            "foresight": [heavy, alt],
            "t2": [light, alt, heavy],
            "t2.verifier": [light, alt, heavy],
            "t2.supervisor": [heavy, alt],
            "t2.reporter": [heavy, alt],
            **self.llm_routes,
        }

    def is_test_database(self) -> bool:
        """The fake LLM may only ever write into a database whose name says it is a test one."""
        name = self.database_url.rsplit("/", 1)[-1].split("?")[0]
        return "test" in name.lower()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
