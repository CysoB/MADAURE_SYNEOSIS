"""Database engines and sessions. Agents only receive the read-only engine."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from synoesis.core.config import get_settings


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache(maxsize=1)
def get_readonly_engine() -> Engine:
    # Defense in depth: read-only role *and* read-only transactions.
    return create_engine(
        get_settings().database_url_readonly,
        pool_pre_ping=True,
        connect_args={"options": "-c default_transaction_read_only=on"},
    )


@contextmanager
def session_scope(readonly: bool = False) -> Iterator[Session]:
    engine = get_readonly_engine() if readonly else get_engine()
    session = sessionmaker(engine, expire_on_commit=False)()
    try:
        yield session
        if not readonly:
            session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
