"""Rate limiting FastAPI dependency.

require_not_rate_limited() is a guard dependency injected into login_password.
It performs the per-IP sliding-window check only, delegating to
rate_svc.check_ip_rate_limit() — per-username check requires body.email which
is not available in a plain dependency (FastAPI body parsing is tied to the
route function's parameter list, not plain Depends functions).

The per-username check is performed inline in app/auth/router.py login_password()
after body is parsed, before calling the auth service.
"""
import redis
from fastapi import Depends, HTTPException, Request, status

from app.core.config import settings
from app.core.dependencies import get_redis
from app.rate_limit import service as rate_svc


def require_not_rate_limited(
    request: Request,
    r: redis.Redis = Depends(get_redis),
) -> None:
    """FastAPI guard dependency — raises 429 if the client IP is rate-limited.

    Delegates to rate_svc.check_ip_rate_limit() for the per-IP sliding window
    check. Per-username check is handled inline in the login_password route
    handler (body.email required).

    Injection pattern in routes:
        _: None = Depends(require_not_rate_limited)

    FastAPI executes all Depends() before calling the route body. The None
    return value is discarded via the `_` binding.

    CRITICAL: request: Request must be declared here (not just in Depends)
    because get_redis reads request.app.state.redis. FastAPI auto-provides
    the same Request object to both this dependency and get_redis.

    Raises:
        HTTPException 429: IP has exceeded RATE_LIMIT_MAX_ATTEMPTS failed
            attempts within RATE_LIMIT_WINDOW_SECONDS. Includes Retry-After
            header (RATE-03).
    """
    ip: str = request.client.host if request.client else "unknown"

    if rate_svc.check_ip_rate_limit(ip=ip, r=r):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)},
        )
