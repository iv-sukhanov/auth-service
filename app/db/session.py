from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, DeclarativeBase

from app.core.config import settings


# Sync engine (D-01: no async, no aiosqlite)
# check_same_thread=False required for SQLite in FastAPI thread pool
engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def set_wal_mode(dbapi_conn, connection_record):
    """Enable WAL mode on every new DBAPI connection (CLAUDE.md requirement)."""
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


# Session factory (D-02: sessions created per-request via get_db() DI)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


# SQLAlchemy 2.0 DeclarativeBase (D-04)
# All ORM models must subclass Base defined here.
class Base(DeclarativeBase):
    pass
