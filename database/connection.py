"""Lazy database connection management.

The original v15 module created a MariaDB engine during import. That made the
entire API fail to import when ``pymysql`` or a database was unavailable, even
for endpoints that do not use data. Engines and sessions are now created only
when a query actually needs them.
"""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Generator, Optional, Tuple

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool, StaticPool

load_dotenv(override=False)

_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker] = None
_engine_url: Optional[str] = None
_lock = threading.RLock()


def _db_settings() -> dict:
    return {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "username": os.getenv("DB_USERNAME", "finance_user"),
        "password": os.getenv("DB_PASSWORD", "finance_password"),
        "database": os.getenv("DB_DATABASE", "finance_db"),
    }


def get_database_url() -> str:
    """Return the configured SQLAlchemy URL without logging credentials."""
    explicit = os.getenv("DATABASE_URL", "").strip()
    if explicit:
        return explicit

    settings = _db_settings()
    return URL.create(
        drivername="mariadb+pymysql",
        username=settings["username"],
        password=settings["password"],
        host=settings["host"],
        port=settings["port"],
        database=settings["database"],
        query={"charset": "utf8mb4"},
    ).render_as_string(hide_password=False)


def _engine_options(database_url: str) -> dict:
    common = {
        "pool_pre_ping": True,
        "echo": os.getenv("SQL_ECHO", "0") == "1",
        "future": True,
    }
    if database_url.startswith("sqlite"):
        common["connect_args"] = {"check_same_thread": False}
        if ":memory:" in database_url:
            common["poolclass"] = StaticPool
        return common

    common.update(
        {
            "poolclass": QueuePool,
            "pool_size": int(os.getenv("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.getenv("DB_MAX_OVERFLOW", "10")),
            "pool_recycle": int(os.getenv("DB_POOL_RECYCLE", "1800")),
            "connect_args": {
                "connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "5")),
            },
        }
    )
    return common


def get_db_engine() -> Engine:
    """Return a cached engine, creating it on first database use."""
    global _engine, _session_factory, _engine_url
    database_url = get_database_url()

    with _lock:
        if _engine is not None and _engine_url == database_url:
            return _engine

        if _engine is not None:
            _engine.dispose()

        _engine = create_engine(database_url, **_engine_options(database_url))
        _session_factory = sessionmaker(
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            bind=_engine,
        )
        _engine_url = database_url
        return _engine


def _get_session_factory() -> sessionmaker:
    global _session_factory
    get_db_engine()
    assert _session_factory is not None
    return _session_factory


@contextmanager
def get_db_session() -> Generator[Session, None, None]:
    """Yield a transactional SQLAlchemy session."""
    session = _get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def get_db() -> Generator[Session, None, None]:
    """FastAPI session dependency."""
    session = _get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def check_db_connection() -> Tuple[bool, Optional[str]]:
    """Return database readiness without exposing connection credentials."""
    try:
        with get_db_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, None
    except Exception as exc:
        return False, f"{type(exc).__name__}: database connection unavailable"


def reset_db_engine() -> None:
    """Dispose cached state. Intended for tests and controlled reconfiguration."""
    global _engine, _session_factory, _engine_url
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _session_factory = None
        _engine_url = None


def get_db_config() -> Optional[dict]:
    """Return legacy DB-API settings, or ``None`` for a SQLite runtime."""
    explicit_url = os.getenv("DATABASE_URL", "").strip()
    if explicit_url.startswith("sqlite"):
        return None
    # Do not attempt a network/database-driver connection merely because the
    # legacy defaults exist.  A MariaDB resolver is enabled only when the
    # deployment explicitly supplies a URL or DB_* settings (Docker does).
    explicit_db_settings = any(
        os.getenv(name)
        for name in ("DB_HOST", "DB_USERNAME", "DB_PASSWORD", "DB_DATABASE")
    )
    if not explicit_url and not explicit_db_settings:
        return None
    return _db_settings().copy()
