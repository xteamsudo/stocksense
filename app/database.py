"""Database engine + session factory.

Works with SQLite (zero-setup default) and PostgreSQL (docker-compose default).
All overselling protection is done with *atomic conditional UPDATE statements*,
which are safe on both databases (see docs/ARCHITECTURE.md).
"""
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app import config


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    kwargs: dict = {"echo": config.SQL_ECHO, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        # timeout = how long a writer waits for the SQLite write lock instead of failing.
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 60}
    else:
        # Per PROCESS. Keep (pool_size + max_overflow) x workers below PostgreSQL's
        # max_connections (default 100). Extra requests simply wait for a free connection.
        kwargs["pool_size"] = config.DB_POOL_SIZE
        kwargs["max_overflow"] = config.DB_MAX_OVERFLOW
        kwargs["pool_timeout"] = 60
    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=60000")
            cur.close()

    return engine


engine = _make_engine(config.DATABASE_URL)
# expire_on_commit=False: objects stay usable after commit (needed for response serialisation).
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    """FastAPI dependency: one session per request. Services commit explicitly;
    anything not committed is rolled back when the session closes."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from app import models  # noqa: F401  (register tables)

    if engine.dialect.name == "postgresql":
        # Several uvicorn workers start at once: an advisory lock makes exactly one of them
        # create the schema while the others wait (otherwise CREATE TYPE/TABLE can race).
        with engine.begin() as conn:
            conn.execute(text("SELECT pg_advisory_xact_lock(727274)"))
            Base.metadata.create_all(bind=conn)
    else:
        Base.metadata.create_all(bind=engine)
