import os
from collections.abc import Iterator
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

load_dotenv()

DATABASE_URL: str = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://soporte:soporte@localhost:5432/ecommerce_soporte"
)


def crear_engine(url: str = DATABASE_URL) -> Engine:
    """Crea un engine; en SQLite activa las foreign keys (vienen apagadas por defecto)."""
    es_sqlite = url.startswith("sqlite")
    en_memoria = es_sqlite and ":memory:" in url
    engine = create_engine(
        url,
        connect_args={"check_same_thread": False} if es_sqlite else {},
        # En memoria cada conexión sería una base distinta: se comparte una sola.
        poolclass=StaticPool if en_memoria else None,
    )
    if es_sqlite:

        @event.listens_for(engine, "connect")
        def _activar_fk(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


engine: Engine = crear_engine()
SessionLocal: sessionmaker[Session] = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Dependencia de FastAPI: abre una sesión por request y la cierra al final."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
