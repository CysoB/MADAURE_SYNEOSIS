"""LLM providers behind one interface: Groq, any OpenAI-compatible server (vLLM), and a
fallback chain guarded by circuit breakers. All calls return validated Pydantic objects."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.utils.json import parse_partial_json
from pydantic import BaseModel

from synoesis.core.config import Settings
from synoesis.core.metrics import LLM_ERRORS, LLM_RATE_LIMITED, LLM_TOKENS
from synoesis.core.telemetry import (
    GEN_AI_INPUT_TOKENS,
    GEN_AI_OPERATION,
    GEN_AI_OUTPUT_TOKENS,
    GEN_AI_REQUEST_MODEL,
    GEN_AI_SYSTEM,
    get_tracer,
)
from synoesis.llm.budgets import Budget, BudgetExceeded, CircuitBreaker
from synoesis.llm.quota import ModelState, QuotaBook, SqlStateStore
from synoesis.llm.ratelimit import RateLimitPacer
from synoesis.llm.shares import daily_share
from synoesis.llm.usage import UsageRecord, UsageRecorder, is_rate_limit
from synoesis.prompts import fixed_first, name_of

log = logging.getLogger(__name__)
ModelTier = Literal["light", "large"]


class LLMError(RuntimeError):
    pass


class InvalidOutput(LLMError):
    """The model answered, but not in the expected shape: asking again is pointless."""


class ProviderUnavailable(LLMError):
    """Quota, network or open circuit: the same request may work later."""

    def __init__(self, message: str, retry_at: datetime | None = None) -> None:
        super().__init__(message)
        self.retry_at = retry_at


def _salvaged[T: BaseModel](schema: type[T], content: Any, purpose: str) -> T | None:
    """Schemas that can keep the valid part of a malformed answer say so with `salvage`."""
    salvage = getattr(schema, "salvage", None)
    if salvage is None or not isinstance(content, str) or not content.strip():
        return None
    try:
        data = parse_partial_json(content)
    except ValueError:
        return None
    kept: T | None = salvage(data) if isinstance(data, dict) else None
    log.info("structured output salvaged=%s purpose=%s", kept is not None, purpose)
    return kept


class QuotaExhausted(ProviderUnavailable):
    """Every model able to do this task is paused or kept for more urgent work."""


class RequestRefused(LLMError):
    """HTTP 400 or 413: this model cannot answer this request. Another one may."""


@dataclass
class LLMResult[T: BaseModel]:
    output: T
    input_tokens: int
    output_tokens: int
    model: str
    provider: str
    latency_s: float


class LLMProvider(Protocol):
    name: str

    def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        tier: ModelTier,
        budget: Budget,
        purpose: str = "qa",
    ) -> LLMResult[T]: ...

    def stream_text(
        self, system: str, user: str, tier: ModelTier, budget: Budget, purpose: str = "qa"
    ) -> Iterator[str]:
        """Yields raw text deltas of a JSON-object answer (parsed by the caller)."""
        ...


def retry_after(exc: BaseException) -> float:
    """Seconds asked by a 429 (60 when the response does not say)."""
    from synoesis.llm.ratelimit import parse_duration

    headers = getattr(getattr(exc, "response", None), "headers", None) or {}
    return parse_duration(headers.get("retry-after")) or 60.0


def _expected_tokens(system: str, user: str) -> int:
    """Rough size of a call, answer included, bounded by the smallest window seen (8 000)."""
    return min(7000, (len(system) + len(user)) // 3 + 1200)


def _usage_of(message: Any) -> tuple[int, int]:
    usage = getattr(message, "usage_metadata", None) or {}
    return int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


def _cached_of(message: Any) -> int:
    """Input tokens the provider read from its own prompt cache, when it says so."""
    usage = getattr(message, "usage_metadata", None) or {}
    return int((usage.get("input_token_details") or {}).get("cache_read") or 0)


BULK = ("translate", "claims", "classify", "label")  # long lists, checked by code afterwards


class LangChainProvider:
    """Structured output through LangChain chat models (json_schema response format).
    429s are retried by the vendor SDK, which honours `Retry-After`; what still fails is
    recorded as `rate_limited` in the usage table."""

    def __init__(
        self,
        name: str,
        models: dict[ModelTier, str],
        factory: Callable[[str, float], BaseChatModel],
        recorder: UsageRecorder | None = None,
        pacer: RateLimitPacer | None = None,
        routes: dict[str, list[str]] | None = None,
        quota: QuotaBook | None = None,
        shares: Callable[[str, list[ModelState]], datetime | None] | None = None,
    ) -> None:
        self.shares = shares
        self.routes = routes or {}
        self.quota = quota
        self.name = name
        self.models = models
        self.factory = factory
        self.recorder = recorder
        self.pacer = pacer

    def _record(
        self,
        model: str,
        purpose: str,
        tokens: tuple[int, int],
        started: float,
        status: str,
        ttft_ms: float | None = None,
        error: str | None = None,
        cached: int = 0,
    ) -> None:
        LLM_TOKENS.labels(self.name, "input").inc(tokens[0])
        LLM_TOKENS.labels(self.name, "output").inc(tokens[1])
        if self.recorder:
            self.recorder(
                UsageRecord(
                    self.name,
                    model,
                    purpose,
                    tokens[0],
                    tokens[1],
                    (time.monotonic() - started) * 1000,
                    status,
                    ttft_ms,
                    cached,
                    error,
                )
            )

    def candidates(self, purpose: str, tier: ModelTier) -> list[str]:
        """Models allowed for a task, in order: its own route, then its family's ("t2" for
        "t2.research"), then the tier. The question never has a say in it."""
        route = self.routes.get(purpose) or self.routes.get(purpose.split(".")[0])
        return list(dict.fromkeys(route or [self.models[tier]]))

    def _pick(self, purpose: str, tier: ModelTier) -> list[str]:
        """Candidates that may be called now; raises when all of them must wait."""
        models = self.candidates(purpose, tier)
        if self.quota is None:
            return models
        waits = {m: self.quota.ready_at(m) for m in models}
        ready = [m for m, at in waits.items() if at is None]
        if not ready:
            soonest = min(at for at in waits.values() if at is not None)
            raise QuotaExhausted(
                f"{self.name}: quota reserved or spent for {purpose}, "
                f"next try {soonest:%Y-%m-%d %H:%M} UTC",
                soonest,
            )
        if self.shares and (until := self.shares(purpose, [self.quota.state(m) for m in models])):
            raise QuotaExhausted(
                f"{self.name}: daily share of this use spent ({purpose}), "
                f"next try {until:%Y-%m-%d %H:%M} UTC",
                until,
            )
        return ready

    def _failed(self, model: str, purpose: str, started: float, exc: Exception) -> LLMError:
        status = "rate_limited" if is_rate_limit(exc) else "error"
        if status == "rate_limited":
            LLM_RATE_LIMITED.labels(self.name).inc()
        self._record(model, purpose, (0, 0), started, status, error=type(exc).__name__)
        if status == "rate_limited":
            seconds = retry_after(exc)
            until = self.quota.pause(model, seconds, "HTTP 429") if self.quota else None
            return QuotaExhausted(f"{self.name} rate_limited: {model}", until)
        # 400: this model cannot produce the schema; 413: the text is over its token window.
        refused = getattr(exc, "status_code", None) in (400, 413)
        kind = RequestRefused if refused else LLMError
        return kind(f"{self.name} {status}: {type(exc).__name__}")

    def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        tier: ModelTier,
        budget: Budget,
        purpose: str = "qa",
    ) -> LLMResult[T]:
        budget.check()
        last: LLMError | None = None
        for model in self._pick(purpose, tier):
            try:
                return self._generate(model, system, user, schema, budget, purpose)
            except (QuotaExhausted, RequestRefused) as exc:
                last = exc  # paused or unable to answer: the next one of the route may
        assert last is not None
        raise last

    def _chat(self, model: str, budget: Budget, purpose: str) -> BaseChatModel:
        chat = self.factory(model, budget.remaining_seconds)
        # On a batch, gpt-oss spends its whole answer thinking and writes nothing (HTTP 400).
        if "gpt-oss" in model and purpose in BULK and hasattr(chat, "reasoning_effort"):
            chat.reasoning_effort = "low"
        return chat

    def _generate[T: BaseModel](
        self, model: str, system: str, user: str, schema: type[T], budget: Budget, purpose: str
    ) -> LLMResult[T]:
        system, user = fixed_first(system, user)
        if self.pacer:
            self.pacer.wait(model, _expected_tokens(system, user))
        chat = self._chat(model, budget, purpose).with_structured_output(
            schema, method="json_schema", include_raw=True
        )
        started = time.monotonic()
        with get_tracer().start_as_current_span("llm.generate") as span:
            span.set_attribute(GEN_AI_SYSTEM, self.name)
            span.set_attribute(GEN_AI_REQUEST_MODEL, model)
            span.set_attribute("synoesis.prompt", name_of(system))
            span.set_attribute(GEN_AI_OPERATION, "chat")
            try:
                result: Any = chat.invoke([SystemMessage(system), HumanMessage(user)])
            except Exception as exc:
                raise self._failed(model, purpose, started, exc) from exc
            tokens = _usage_of(result["raw"])
            cached = _cached_of(result["raw"])
            span.set_attribute(GEN_AI_INPUT_TOKENS, tokens[0])
            span.set_attribute(GEN_AI_OUTPUT_TOKENS, tokens[1])
        budget.record(*tokens)
        parsed = result.get("parsed")
        if (
            result.get("parsing_error") or not isinstance(parsed, schema)
        ) and schema.__name__ == "LLMAnswer":
            raw = result.get("raw")
            content = getattr(raw, "content", "") if raw is not None else ""
            if isinstance(content, str) and content.strip():
                from synoesis.agents.structured import parse_answer

                repaired, trace = parse_answer(content)
                if repaired is not None:
                    log.info(
                        "structured output repaired purpose=%s repair=%s",
                        purpose,
                        trace.get("repair"),
                    )
                    parsed = repaired
        if not isinstance(parsed, schema):
            parsed = _salvaged(schema, getattr(result.get("raw"), "content", ""), purpose)
        if result.get("parsing_error") and not isinstance(parsed, schema):
            self._record(model, purpose, tokens, started, "error", error="invalid output")
            raise InvalidOutput("invalid structured output")
        if not isinstance(parsed, schema):
            self._record(model, purpose, tokens, started, "error", error="invalid output")
            raise InvalidOutput("invalid structured output")
        self._record(model, purpose, tokens, started, "ok", cached=cached)
        return LLMResult(parsed, tokens[0], tokens[1], model, self.name, time.monotonic() - started)

    def stream_text(
        self, system: str, user: str, tier: ModelTier, budget: Budget, purpose: str = "qa"
    ) -> Iterator[str]:
        budget.check()
        emitted = False
        last: QuotaExhausted | None = None
        for model in self._pick(purpose, tier):
            try:
                for text in self._stream(model, system, user, budget, purpose):
                    emitted = True
                    yield text
                return
            except QuotaExhausted as exc:
                if emitted:  # tokens already sent cannot be taken back
                    raise
                last = exc
        assert last is not None
        raise last

    def _stream(
        self, model: str, system: str, user: str, budget: Budget, purpose: str
    ) -> Iterator[str]:
        system, user = fixed_first(system, user)
        if self.pacer:
            self.pacer.wait(model, _expected_tokens(system, user))
        chat = self.factory(model, budget.remaining_seconds).bind(
            response_format={"type": "json_object"}
        )
        started = time.monotonic()
        ttft_ms: float | None = None
        tokens, cached = (0, 0), 0
        with get_tracer().start_as_current_span("llm.stream") as span:
            span.set_attribute(GEN_AI_SYSTEM, self.name)
            span.set_attribute(GEN_AI_REQUEST_MODEL, model)
            span.set_attribute("synoesis.prompt", name_of(system))
            span.set_attribute(GEN_AI_OPERATION, "chat")
            try:
                for chunk in chat.stream([SystemMessage(system), HumanMessage(user)]):
                    in_tok, out_tok = _usage_of(chunk)
                    if in_tok or out_tok:
                        tokens = (tokens[0] + in_tok, tokens[1] + out_tok)
                        cached += _cached_of(chunk)
                    text = chunk.content if isinstance(chunk.content, str) else ""
                    if text:
                        if ttft_ms is None:
                            ttft_ms = (time.monotonic() - started) * 1000
                        yield text
            except Exception as exc:
                raise self._failed(model, purpose, started, exc) from exc
            span.set_attribute(GEN_AI_INPUT_TOKENS, tokens[0])
            span.set_attribute(GEN_AI_OUTPUT_TOKENS, tokens[1])
        budget.record(*tokens)
        self._record(model, purpose, tokens, started, "ok", ttft_ms, cached=cached)


class FallbackProvider:
    def __init__(self, providers: list[LLMProvider], breakers: dict[str, CircuitBreaker]) -> None:
        self.providers = providers
        self.breakers = breakers
        self.name = "+".join(p.name for p in providers)

    @staticmethod
    def _may_use(provider: LLMProvider, purpose: str) -> bool:
        """The backup services only receive public content, unless the analyst agreed."""
        from synoesis.llm.consent import may_leave

        return provider.name not in BACKUPS or may_leave(purpose)

    def stream_text(
        self, system: str, user: str, tier: ModelTier, budget: Budget, purpose: str = "qa"
    ) -> Iterator[str]:
        """Streams from the first provider whose breaker is closed (no mid-stream fallback:
        tokens already sent to the client cannot be taken back)."""
        for i, provider in enumerate(self.providers):
            breaker = self.breakers[provider.name]
            if breaker.is_open or not self._may_use(provider, purpose):
                continue
            emitted = False
            try:
                for text in provider.stream_text(system, user, tier, budget, purpose):
                    emitted = True
                    yield text
            except BudgetExceeded:
                raise
            except QuotaExhausted:
                if emitted or i == len(self.providers) - 1:
                    raise
                continue
            except Exception:
                breaker.failure()
                LLM_ERRORS.labels(provider.name).inc()
                raise
            breaker.success()
            return
        raise LLMError("no provider available (circuits open)")

    def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        tier: ModelTier,
        budget: Budget,
        purpose: str = "qa",
    ) -> LLMResult[T]:
        errors: list[str] = []
        invalid = 0
        retry_at: datetime | None = None
        for provider in self.providers:
            breaker = self.breakers[provider.name]
            if not self._may_use(provider, purpose):
                errors.append(f"{provider.name}: accord de l'analyste absent")
                continue
            if breaker.is_open:
                errors.append(f"{provider.name}: circuit open")
                continue
            try:
                result = provider.generate(system, user, schema, tier, budget, purpose)
            except BudgetExceeded:
                raise
            except QuotaExhausted as exc:
                # A spent quota is not a broken service: the breaker stays closed.
                errors.append(str(exc))
                if exc.retry_at:
                    retry_at = min(retry_at or exc.retry_at, exc.retry_at)
                continue
            except Exception as exc:
                # A text this model cannot read says nothing about the health of the service.
                if not isinstance(exc, InvalidOutput | RequestRefused):
                    breaker.failure()
                LLM_ERRORS.labels(provider.name).inc()
                log.warning("LLM provider %s failed: %s", provider.name, exc)
                errors.append(f"{provider.name}: {type(exc).__name__}")
                invalid += isinstance(exc, InvalidOutput)
                continue
            breaker.success()
            return result
        detail = "; ".join(errors) or "no provider configured"
        if errors and invalid == len(errors):
            raise InvalidOutput(detail)
        raise ProviderUnavailable(detail, retry_at)


def _groq(settings: Settings, recorder: UsageRecorder | None) -> LangChainProvider:
    from langchain_groq import ChatGroq

    key = settings.groq_api_key.get_secret_value()
    if not key:
        raise LLMError("GROQ_API_KEY is not set (or use LLM_PROVIDER=openai_compatible)")

    quota = QuotaBook("groq", SqlStateStore(), settings.llm_reserves)
    pacer = RateLimitPacer(on_headers=quota.observe)
    http_client = pacer.http_client()

    def factory(model: str, timeout: float) -> BaseChatModel:
        return ChatGroq(
            model_name=model,
            api_key=key,
            temperature=0,
            timeout=timeout,
            # A 429 pauses the model and moves on to the next one of the route.
            max_retries=0,
            http_client=http_client,
        )

    models: dict[ModelTier, str] = {
        "light": settings.llm_model_light,
        "large": settings.llm_model_heavy,
    }
    return LangChainProvider(
        "groq", models, factory, recorder, pacer, settings.routes(), quota, daily_share()
    )


def check_models(settings: Settings) -> dict[str, bool]:
    """Ask Groq which of the configured models it serves and store the answer: a model that
    was withdrawn leaves the routes instead of failing at each call."""
    import httpx

    key = settings.groq_api_key.get_secret_value()
    if settings.llm_provider != "groq" or not key:
        return {}
    wanted = {m for route in settings.routes().values() for m in route}
    wanted |= {settings.llm_model_light, settings.llm_model_heavy}
    response = httpx.get(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {key}"},
        timeout=15,
    )
    response.raise_for_status()
    served = {m["id"] for m in response.json().get("data", []) if m.get("active", True)}
    QuotaBook("groq", SqlStateStore()).set_available(served, wanted)
    if absent := wanted - served:
        log.warning("models not served by Groq: %s", ", ".join(sorted(absent)))
    return {m: m in served for m in sorted(wanted)}


def _backup(
    settings: Settings, recorder: UsageRecorder | None, name: str, base_url: str, model: str
) -> LangChainProvider | None:
    """OpenAI-compatible free service, silent until its key is in the environment."""
    from langchain_openai import ChatOpenAI

    key = getattr(settings, f"{name}_api_key")
    if not key.get_secret_value() or not model:
        return None

    def factory(model: str, timeout: float) -> BaseChatModel:
        return ChatOpenAI(
            model=model,
            base_url=base_url,
            temperature=0,
            api_key=key,
            timeout=timeout,
            max_retries=0,
        )

    quota = QuotaBook(name, SqlStateStore(), settings.llm_reserves)
    return LangChainProvider(name, {"light": model, "large": model}, factory, recorder, quota=quota)


BACKUPS = {
    "cerebras": "https://api.cerebras.ai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "openrouter": "https://openrouter.ai/api/v1",
}


def _openai_compatible(settings: Settings, recorder: UsageRecorder | None) -> LangChainProvider:
    from langchain_openai import ChatOpenAI

    def factory(model: str, timeout: float) -> BaseChatModel:
        return ChatOpenAI(
            model=model,
            base_url=settings.openai_compat_base_url,
            temperature=0,
            api_key=settings.openai_compat_api_key,
            timeout=timeout,
            max_retries=settings.llm_max_retries_429,
        )

    model = settings.openai_compat_model
    return LangChainProvider(
        "openai_compatible", {"light": model, "large": model}, factory, recorder
    )


def build_provider(settings: Settings, recorder: UsageRecorder | None = None) -> LLMProvider:
    if settings.llm_provider == "fake":
        from synoesis.llm.fake import FakeQAProvider

        if settings.env != "test" and not settings.is_test_database():
            raise RuntimeError(
                "LLM_PROVIDER=fake is refused outside a test database: simulated claims "
                "would pollute real events (set LLM_PROVIDER=groq)"
            )

        log.warning("LLM_PROVIDER=fake: answers are simulated, for offline demos and tests only")
        return FakeQAProvider(recorder)
    primary = (
        _groq(settings, recorder)
        if settings.llm_provider == "groq"
        else _openai_compatible(settings, recorder)
    )
    providers: list[LLMProvider] = [primary]
    if (
        settings.llm_fallback_provider == "openai_compatible"
        and primary.name != "openai_compatible"
    ):
        providers.append(_openai_compatible(settings, recorder))
    for name, base_url in BACKUPS.items():
        if extra := _backup(settings, recorder, name, base_url, getattr(settings, f"{name}_model")):
            providers.append(extra)
    breakers = {
        p.name: CircuitBreaker(settings.breaker_failures, settings.breaker_reset_s)
        for p in providers
    }
    return FallbackProvider(providers, breakers)
