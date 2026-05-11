import time
from contextlib import asynccontextmanager

import redis as redis_lib
from argon2 import PasswordHasher
from argon2.profiles import RFC_9106_LOW_MEMORY
from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth.router import router as auth_router
from app.core.config import settings
from app.core.dependencies import get_db, get_redis
from app.db.session import engine


def _benchmark_argon2() -> PasswordHasher:
    """Instantiate and benchmark Argon2id with RFC_9106_LOW_MEMORY profile.

    Measures 3 hash operations and takes the average.
    Raises RuntimeError if average is outside 40–100ms (INFRA-04, CLAUDE.md).
    Returns the configured PasswordHasher for storage on app.state.

    Parameters (verified from argon2-cffi source, RFC 9106 LOW_MEMORY):
        time_cost=3, memory_cost=65536 (64 MiB), parallelism=4,
        hash_len=32, salt_len=16, type=Argon2id
    """
    ph = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)
    samples = 3
    times = []
    for _ in range(samples):
        t0 = time.perf_counter()
        ph.hash("argon2_benchmark_calibration_phase1")
        times.append(time.perf_counter() - t0)

    avg = sum(times) / len(times)
    if not (0.040 <= avg <= 0.100):
        raise RuntimeError(
            f"Argon2id benchmark avg={avg:.3f}s is outside the 40–100ms target range. "
            f"Individual samples: {[f'{t:.3f}s' for t in times]}. "
            "Either tune RFC_9106_LOW_MEMORY parameters or check hardware capability."
        )
    return ph


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle manager (replaces deprecated @app.on_event).

    Startup sequence:
    1. Connect Redis client and store on app.state.redis
    2. Benchmark Argon2id — raises RuntimeError if outside 40–100ms range
    3. Store configured PasswordHasher on app.state.argon2_hasher (Phase 2 use)

    Shutdown sequence:
    4. Close Redis connection pool
    5. Dispose SQLAlchemy engine connection pool
    """
    # 1. Redis client — sync, thread-safe connection pool (D-01 sync choice)
    r = redis_lib.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    app.state.redis = r

    # 2 & 3. Argon2id benchmark (INFRA-04)
    app.state.argon2_hasher = _benchmark_argon2()

    yield  # Application runs here

    # 4. Shutdown: release resources
    app.state.redis.close()
    engine.dispose()


app = FastAPI(
    title="Secure Authentication Service",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(auth_router, prefix="/auth")


@app.get("/health")
def health_check(
    db: Session = Depends(get_db),
    r: redis_lib.Redis = Depends(get_redis),
):
    """Return connectivity status for SQLite and Redis.

    Always returns HTTP 200 with a JSON body indicating per-component status.
    The `status` field is "ok" when both components are healthy, "degraded" otherwise.

    Phase 1 decision: 200 always (simpler for demo; 503 can be added in Phase 2).
    """
    # Check SQLite
    try:
        db.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception as exc:
        db_status = f"error: {exc}"

    # Check Redis
    try:
        r.ping()
        redis_status = "ok"
    except Exception as exc:
        redis_status = f"error: {exc}"

    overall = "ok" if (db_status == "ok" and redis_status == "ok") else "degraded"

    return JSONResponse(
        status_code=200,
        content={
            "status": overall,
            "db": db_status,
            "redis": redis_status,
        },
    )
