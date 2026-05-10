from typing import Generator

import redis
from fastapi import Request
from sqlalchemy.orm import Session

from app.db.session import SessionLocal


def get_db() -> Generator[Session, None, None]:
    """Yield a synchronous SQLAlchemy session per request.

    Lifecycle (D-02):
    - Opens a new session from SessionLocal at the start of each request.
    - Commits on successful response (safety net; routes may commit explicitly for writes).
    - Rolls back on any exception to prevent partial writes.
    - Always closes the session to return the connection to the pool.
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_redis(request: Request) -> redis.Redis:
    """Return the shared Redis client stored in app.state.

    The client is a thread-safe connection pool created once in the lifespan
    startup handler and stored at app.state.redis.
    """
    return request.app.state.redis
