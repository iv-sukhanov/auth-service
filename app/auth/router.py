import redis
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import schemas, service
from app.auth.dependencies import get_current_user
from app.core.config import settings
from app.core.dependencies import get_db, get_redis
from app.models.user import User
from app.rate_limit import service as rate_limit_service
from app.rate_limit.dependencies import require_not_rate_limited

router = APIRouter(tags=["auth"])


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

@router.post("/register", response_model=schemas.RegisterResponse)
def register(
    request: Request,
    body: schemas.RegisterRequest,
    db: Session = Depends(get_db),
) -> schemas.RegisterResponse:
    """Register a new user.

    Returns TOTP secret, provisioning URI, and base64-encoded QR code PNG.
    On duplicate email returns 400 (not 409) — acceptable for demo.
    """
    hasher = request.app.state.argon2_hasher
    try:
        result = service.register_user(
            email=body.email,
            password=body.password,
            db=db,
            hasher=hasher,
        )
        return result
    except service.UserAlreadyExists:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Registration failed",
        )


# ---------------------------------------------------------------------------
# Step 1: Password → session token
# ---------------------------------------------------------------------------

@router.post("/login/password", response_model=schemas.LoginPasswordResponse)
def login_password(
    request: Request,
    body: schemas.LoginPasswordRequest,
    db: Session = Depends(get_db),
    r: redis.Redis = Depends(get_redis),
    _: None = Depends(require_not_rate_limited),
) -> schemas.LoginPasswordResponse:
    """Initiate login: verify password and return a 256-bit temporary session token.

    Both "email not found" and "password incorrect" return the same 401 with
    'Invalid email or password' — prevents email enumeration (AUTH-10, D-12).

    Rate limiting (Phase 3):
    - Pre-check: require_not_rate_limited dependency checks per-IP sliding window.
    - Inline: per-username check runs here after body.email is available (D-03).
    - Recording: record_failure() called in except AuthenticationFailed block.
    """
    hasher = request.app.state.argon2_hasher
    # D-05: normalize email for rate limit key consistency (prevents case-variation bypass)
    email_lower: str = body.email.lower()
    ip: str = request.client.host if request.client else "unknown"

    # Per-username rate limit check — must be inline (body not available in Depends)
    if rate_limit_service.check_username_rate_limit(
        email=email_lower,
        r=r,
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)},
        )

    try:
        result = service.login_password(
            email=email_lower,
            password=body.password,
            db=db,
            redis_client=r,
            hasher=hasher,
        )
        return result
    except service.AuthenticationFailed:
        # Record failure for both IP and username sorted sets (RATE-01, RATE-02)
        rate_limit_service.record_failure(
            ip=ip,
            email=email_lower,
            r=r,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Login failed",
        )


# ---------------------------------------------------------------------------
# Step 2: TOTP code → JWT + refresh token
# ---------------------------------------------------------------------------

@router.post("/login/totp", response_model=schemas.LoginTOTPResponse)
def login_totp(
    body: schemas.LoginTOTPRequest,
    db: Session = Depends(get_db),
    r: redis.Redis = Depends(get_redis),
) -> schemas.LoginTOTPResponse:
    """Complete 2-step login: verify TOTP code and return JWT + refresh token.

    Returns 401 for all failures (expired session, invalid TOTP, replayed TOTP)
    with 'Invalid session token or TOTP code' — prevents factor enumeration (AUTH-10).
    """
    try:
        result = service.login_totp(
            session_token=body.session_token,
            totp_code=body.totp_code,
            db=db,
            redis_client=r,
        )
        return result
    except service.AuthenticationFailed:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid session token or TOTP code",
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Login failed",
        )


# ---------------------------------------------------------------------------
# Token refresh with rotation
# ---------------------------------------------------------------------------

@router.post("/token/refresh", response_model=schemas.TokenRefreshResponse)
def token_refresh(
    body: schemas.TokenRefreshRequest,
    db: Session = Depends(get_db),
    r: redis.Redis = Depends(get_redis),
) -> schemas.TokenRefreshResponse:
    """Rotate refresh token and issue new access token.

    Old refresh token is invalidated; new refresh token returned.
    Returns 401 if refresh token is invalid or expired.
    """
    try:
        result = service.refresh_access_token(
            old_refresh_token=body.refresh_token,
            db=db,
            redis_client=r,
        )
        return result
    except service.AuthenticationFailed:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Token refresh failed",
        )


# ---------------------------------------------------------------------------
# Logout
# ---------------------------------------------------------------------------

@router.post("/logout")
def logout(
    body: schemas.LogoutRequest,
    r: redis.Redis = Depends(get_redis),
) -> dict:
    """Invalidate the refresh token immediately.

    Always returns 200; deleting an already-expired token is a no-op.
    """
    return service.logout(refresh_token=body.refresh_token, redis_client=r)


# ---------------------------------------------------------------------------
# Profile (JWT-protected)
# ---------------------------------------------------------------------------

@router.get("/me", response_model=schemas.MeResponse)
def get_me(
    current_user: User = Depends(get_current_user),
) -> schemas.MeResponse:
    """Return the authenticated user's profile.

    Requires Authorization: Bearer <JWT access token>.
    Returns 401 if token is missing, invalid, or expired.
    """
    return schemas.MeResponse(
        id=current_user.id,
        email=current_user.email,
        created_at=current_user.created_at.isoformat(),
        totp_secret=current_user.totp_secret,
    )
