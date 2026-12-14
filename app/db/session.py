import os
from collections.abc import Iterator
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

load_dotenv()

DATABASE_URL: str = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://support:support@localhost:5432/ecommerce_support"
)


def create_db_engine(url: str = DATABASE_URL) -> Engine:
    """Create an engine; on SQLite, turn on foreign keys (they are off by default)."""
    is_sqlite = url.startswith("sqlite")
    in_memory = is_sqlite and ":memory:" in url
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False} if is_sqlite else {},
        # In memory, each connection would be a different database: share a single one.
        poolclass=StaticPool if in_memory else None,
    )
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine: Engine = create_db_engine()
SessionLocal: sessionmaker[Session] = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: open one session per request and close it at the end."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
