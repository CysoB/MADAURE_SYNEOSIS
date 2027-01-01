"""Shared fixtures: no network, no Docker."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import httpx
import pytest
from helpers import FakeWeb

from synoesis.core.config import Settings
from synoesis.core.storage import MemoryObjectStore
from synoesis.ingest.connectors.base import IngestContext, build_context
from synoesis.ingest.core.models import QuarantinedItem


@pytest.fixture(autouse=True)
def default_flow() -> Iterator[None]:
    """The settings the user chose on this machine must not change a test."""
    from synoesis.flow import settings as flow

    flow._kept.update(at=float("inf"), value=flow.FlowSettings(collect=True, analyse=True))
    yield
    flow.forget()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        contact_email="tests@example.org",
        prompt_guard_enabled=False,
        embedding_backend="hashing",
        llm_provider="fake",
        env="test",
    )


@pytest.fixture
def web() -> FakeWeb:
    return FakeWeb()


@pytest.fixture
def make_ctx(
    settings: Settings, web: FakeWeb
) -> Callable[[], tuple[IngestContext, list[QuarantinedItem]]]:
    def factory() -> tuple[IngestContext, list[QuarantinedItem]]:
        quarantined: list[QuarantinedItem] = []
        ctx = build_context(
            settings,
            MemoryObjectStore(),
            quarantined.append,
            transport=httpx.MockTransport(web.handler),
            sleep=lambda _: None,
        )
        return ctx, quarantined

    return factory
