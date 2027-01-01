"""Integration environment: the Docker services (`make up` or `docker compose up -d postgres
minio redis weaviate`), with an isolated database, bucket and Weaviate collection."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from synoesis.core.config import Settings, get_settings

TEST_DB = "synoesis_test"


def _clear_caches() -> None:
    from synoesis.api.deps import get_qa_service
    from synoesis.core.db import get_engine, get_readonly_engine
    from synoesis.processing.embeddings import get_embedder

    for cached in (get_settings, get_engine, get_readonly_engine, get_qa_service, get_embedder):
        cached.cache_clear()


@pytest.fixture(scope="session")
def integration_settings() -> Iterator[Settings]:
    base = Settings()  # credentials from .env
    admin_url = make_url(base.database_url).set(database="postgres")
    test_url = make_url(base.database_url).set(database=TEST_DB)
    reader_url = make_url(base.database_url_readonly).set(database=TEST_DB)

    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
    admin.dispose()

    overrides = {
        "DATABASE_URL": test_url.render_as_string(hide_password=False),
        "DATABASE_URL_READONLY": reader_url.render_as_string(hide_password=False),
        "MINIO_BUCKET": "synoesis-test",
        # Another base of Redis: an answer kept by a test must never reach the analyst, nor the
        # other way round.
        "REDIS_URL": f"{base.redis_url.rpartition('/')[0]}/15",
        "WEAVIATE_COLLECTION": "SynoesisChunkTest",
        "EMBEDDING_BACKEND": "hashing",
        "PROMPT_GUARD_ENABLED": "false",
        "LLM_PROVIDER": "fake",
        "LANGFUSE_HOST": "",
    }
    previous = {k: os.environ.get(k) for k in overrides}
    os.environ.update(overrides)
    _clear_caches()

    from synoesis.core.jobs import get_redis

    get_redis(get_settings().redis_url).flushdb()

    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")

    from synoesis.projections.weaviate_sync import connect_weaviate

    settings = get_settings()
    client = connect_weaviate(settings)
    client.collections.delete(settings.weaviate_collection)
    client.close()
    yield settings

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    _clear_caches()
