from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

# libpq-style options that hosted Postgres URLs (Render, Neon, Supabase) carry but asyncpg rejects.
_LIBPQ_ONLY = ("sslmode", "channel_binding")


def normalize_db_url(url: str) -> tuple[URL, dict[str, Any]]:
    """Turn a hosted Postgres URL into one SQLAlchemy+asyncpg accepts.

    Providers hand out ``postgres://`` or ``postgresql://...?sslmode=require``; the bot needs
    ``postgresql+asyncpg://`` and asyncpg takes SSL as a connect argument, not a query option.
    Returns the URL and the connect_args for create_async_engine.
    """
    u = make_url(url.strip())
    if u.drivername in ("postgres", "postgresql", "postgresql+psycopg2", "postgresql+psycopg"):
        u = u.set(drivername="postgresql+asyncpg")
    connect_args: dict[str, Any] = {}
    if u.drivername == "postgresql+asyncpg":
        sslmode = u.query.get("sslmode")
        if isinstance(sslmode, tuple):
            sslmode = sslmode[-1]
        if sslmode and sslmode != "disable":
            connect_args["ssl"] = sslmode  # asyncpg accepts libpq mode names: require, verify-full, ...
        u = u.difference_update_query(_LIBPQ_ONLY)
    return u, connect_args


def make_engine(url: str) -> AsyncEngine:
    u, connect_args = normalize_db_url(url)
    engine = create_async_engine(u, pool_pre_ping=True, connect_args=connect_args)
    if u.drivername.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return engine


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
