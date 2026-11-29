"""PostgreSQL connection management for the business platform."""

from __future__ import annotations

import os
import logging
from collections.abc import Generator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from dotenv import load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent
ENV_FILE = PROJECT_ROOT / ".env"
# Load from the project root, independent of the process working directory.
# python-dotenv defaults to override=False so explicit environment settings win.
load_dotenv(ENV_FILE, override=False)
CURRENT_SCHEMA_REVISION = "0005_delivery_tracking"
logger = logging.getLogger(__name__)


class DatabaseNotConfigured(RuntimeError):
    """Raised when a database-backed feature is used without a configured DSN."""


def database_url() -> URL:
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise DatabaseNotConfigured("Set DATABASE_URL to a PostgreSQL database before using business management features.")
    try:
        parsed = make_url(value)
    except Exception as exc:
        raise DatabaseNotConfigured("DATABASE_URL is not a valid SQLAlchemy connection URL.") from exc
    drivername = "postgresql+psycopg" if parsed.drivername in {"postgres", "postgresql"} else parsed.drivername
    if drivername != "postgresql+psycopg":
        raise DatabaseNotConfigured("Business data must use PostgreSQL through Psycopg 3.")
    if not parsed.database:
        raise DatabaseNotConfigured("DATABASE_URL must include the PostgreSQL database name, such as furniture_business.")
    # make_url decodes percent-escaped credentials; URL.create keeps those
    # credentials as components so SQLAlchemy/Psycopg do not reparse a string.
    return URL.create(
        drivername=drivername,
        username=parsed.username,
        password=parsed.password,
        host=parsed.host,
        port=parsed.port,
        database=parsed.database,
        query=parsed.query,
    )


@lru_cache(maxsize=4)
def _engine_for(url: URL) -> Engine:
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800)


def get_engine() -> Engine:
    return _engine_for(database_url())


def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Provide one request-scoped session and always roll back failed work."""
    try:
        session = get_session_factory()()
    except DatabaseNotConfigured as exc:
        from fastapi import HTTPException

        raise HTTPException(503, str(exc)) from exc
    try:
        yield session
    except SQLAlchemyError as exc:
        try:
            session.rollback()
        except SQLAlchemyError:
            pass
        log_database_error(exc)
        from fastapi import HTTPException

        raise HTTPException(503, database_error_message(exc)) from exc
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database() -> None:
    """Verify PostgreSQL is reachable and has the current migration applied."""
    from sqlalchemy import text

    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
            try:
                revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            except SQLAlchemyError as exc:
                log_database_error(exc)
                raise RuntimeError(database_error_message(exc)) from exc
            if revision != CURRENT_SCHEMA_REVISION:
                raise RuntimeError(f"Database schema revision {revision} is not supported by this application; run `alembic upgrade head`.")
    except SQLAlchemyError as exc:
        log_database_error(exc)
        raise RuntimeError(database_error_message(exc)) from exc


def database_error_message(exc: SQLAlchemyError) -> str:
    """Map known PostgreSQL failures to useful, credential-safe API messages."""
    original = getattr(exc, "orig", None)
    diagnostic = getattr(original, "diag", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(diagnostic, "sqlstate", None)
    safe_detail = str(original).lower() if original is not None else ""
    if sqlstate in {"28P01", "28000"} or "password authentication failed" in safe_detail or "authentication failed" in safe_detail:
        return "PostgreSQL rejected the configured login. Check the username and password in DATABASE_URL."
    if sqlstate == "3D000" or ("database" in safe_detail and "does not exist" in safe_detail):
        return "The database named in DATABASE_URL does not exist. Check the database name."
    if sqlstate in {"42P01", "3F000"}:
        return "The database schema is missing or incomplete. Run `alembic upgrade head`."
    if sqlstate and sqlstate.startswith("08"):
        return "Could not connect to PostgreSQL. Check that the server is running and reachable."
    if isinstance(exc, (TimeoutError,)) or "timeout" in type(original).__name__.lower() or "timed out" in safe_detail:
        return "The PostgreSQL connection timed out. Check the server and network settings."
    if original is not None and type(original).__name__ in {"OperationalError", "InterfaceError"}:
        return "Could not connect to PostgreSQL. Check that the server is running, reachable, and configured in DATABASE_URL."
    return "PostgreSQL could not complete this request. Check the server logs for a safe diagnostic."


def log_database_error(exc: SQLAlchemyError) -> None:
    """Log failure type and SQLSTATE only; driver messages can contain secrets."""
    original = getattr(exc, "orig", None)
    diagnostic = getattr(original, "diag", None)
    sqlstate = getattr(original, "sqlstate", None) or getattr(diagnostic, "sqlstate", None)
    logger.error("PostgreSQL request failed (error_type=%s, sqlstate=%s)", type(original or exc).__name__, sqlstate or "unknown")
