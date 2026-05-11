import base64
import io
import secrets
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
import qrcode
import redis
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.user import User


# ---------------------------------------------------------------------------
# Custom exceptions (AUTH-10: callers raise HTTPException with generic message)
# ---------------------------------------------------------------------------

class AuthenticationFailed(Exception):
    """Raised for ANY authentication failure.

    Never re-raised with details that reveal which factor failed (AUTH-10, D-12).
    Router maps this → HTTP 401 with a generic message.
    """


class UserAlreadyExists(Exception):
    """Raised when email is already registered."""


# ---------------------------------------------------------------------------
# Registration (AUTH-01, D-01, D-02, D-03)
# ---------------------------------------------------------------------------

def register_user(
    email: str,
    password: str,
    db: Session,
    hasher: PasswordHasher,
) -> dict:
    """Register a new user.

    Steps:
    1. Reject duplicate email (raises UserAlreadyExists).
    2. Hash password with Argon2id (RFC_9106_LOW_MEMORY, unique salt per hash).
    3. Generate TOTP secret (base32), provisioning URI, and base64-encoded QR PNG.
    4. Persist User row; commit handled by get_db() lifecycle.
    5. Return dict matching RegisterResponse schema.

    Args:
        email: Validated EmailStr from RegisterRequest.
        password: Plaintext password (min 8 chars validated by schema).
        db: SQLAlchemy session from Depends(get_db).
        hasher: PasswordHasher from request.app.state.argon2_hasher.
    """
    # 1. Argon2id password hash first — ALWAYS hash before DB lookup (CR-04, AUTH-10).
    #    This closes the timing oracle: both "email taken" and "new email" paths
    #    spend ~50ms on Argon2 before any DB query, so response time is equal.
    password_hash = hasher.hash(password)

    # 2. Duplicate email check (hash already computed; discard it if dupe found)
    if db.query(User).filter(User.email == email).first():
        raise UserAlreadyExists()

    # 3. TOTP secret + QR code (D-02: issuer = email domain)
    issuer = email.split("@")[1] if "@" in email else "auth-service"
    secret = pyotp.random_base32()
    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=email, issuer_name=issuer)

    # QR code PNG → base64 (D-01: totp_qr field)
    qr_img = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=10,
        border=4,
    )
    qr_img.add_data(uri)
    qr_img.make(fit=True)
    img = qr_img.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_base64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    # 4. Persist (get_db() commits on request success)
    user = User(email=email, password_hash=password_hash, totp_secret=secret)
    db.add(user)
    db.flush()  # assigns user.id without ending transaction

    # 5. Return RegisterResponse-shaped dict
    return {
        "email": email,
        "totp_secret": secret,
        "totp_uri": uri,
        "totp_qr": qr_base64,
    }


# ---------------------------------------------------------------------------
# Step 1 of 2-step login: password → session token (AUTH-02, D-11)
# ---------------------------------------------------------------------------

def login_password(
    email: str,
    password: str,
    db: Session,
    redis_client: redis.Redis,
    hasher: PasswordHasher,
) -> dict:
    """Verify email + password; return a 256-bit temporary session token.

    Security:
    - Both "email not found" and "password mismatch" raise AuthenticationFailed
      with no detail — prevents email enumeration (AUTH-10, D-12).
    - VerifyMismatchError and InvalidHashError both map to AuthenticationFailed.
    - Session token is secrets.token_urlsafe(32) = 256 bits (D-11).
    - Stored in Redis as session:{token} → str(user_id), TTL = 300s (D-11).
    """
    user = db.query(User).filter(User.email == email).first()
    if not user:
        raise AuthenticationFailed()

    try:
        hasher.verify(user.password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        raise AuthenticationFailed()

    # 256-bit URL-safe session token (D-11)
    session_token = secrets.token_urlsafe(32)
    redis_client.setex(f"session:{session_token}", 300, str(user.id))

    return {"session_token": session_token, "expires_in": 300}


# ---------------------------------------------------------------------------
# Step 2 of 2-step login: TOTP → JWT + refresh token (AUTH-03–06, D-09–11)
# ---------------------------------------------------------------------------

def login_totp(
    session_token: str,
    totp_code: str,
    db: Session,
    redis_client: redis.Redis,
) -> dict:
    """Complete 2-step login: verify TOTP, issue JWT + refresh token.

    Security invariants (CLAUDE.md):
    - PyOTP.verify() performs constant-time TOTP comparison internally (AUTH-04, D-09, CR-02).
    - Replay prevention: totp_used:{user_id}:{totp_code} key set BEFORE issuing
      tokens; 90s TTL (AUTH-05, D-10, CR-01). Code is marked used even if token issuance
      later fails — prevents retry-with-same-code attacks (Pitfall 6).
    - Session token deleted immediately after TOTP success (AUTH-06, D-11).
    - All failure paths raise AuthenticationFailed — no factor leak (AUTH-10, D-12).
    - JWT encoded with algorithm=settings.JWT_ALGORITHM; never from token header.
    """
    # 1. Look up session token → user_id
    user_id_bytes = redis_client.get(f"session:{session_token}")
    if not user_id_bytes:
        raise AuthenticationFailed()

    user_id = int(user_id_bytes)

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise AuthenticationFailed()

    # 2. Verify TOTP code (valid_window=1 = ±1 step = ±30s clock drift tolerance).
    #    PyOTP.verify() performs constant-time comparison of the actual code strings
    #    internally. Wrapping the boolean result in an outer constant-time comparison
    #    provides ZERO additional protection — the sensitive comparison already
    #    happened inside PyOTP. CR-02 fix: call .verify() directly (AUTH-04).
    totp = pyotp.TOTP(user.totp_secret)
    if not totp.verify(totp_code, valid_window=1):
        raise AuthenticationFailed()

    # 3. Replay prevention: reject if code was already used in this window
    replay_key = f"totp_used:{user_id}:{totp_code}"
    if redis_client.exists(replay_key):
        raise AuthenticationFailed()

    # 4. Mark code as used BEFORE issuing tokens (Pitfall 6 prevention, AUTH-05, D-10)
    # CR-01 fix: TTL must be 90s, not 30s. totp.verify(valid_window=1) accepts
    # codes from the previous, current, and next 30-second windows — a total span
    # of up to 90 seconds. A 30s TTL allowed replay within the unguarded window.
    # NOTE: Intentionally overrides D-10/CLAUDE.md literal "30s"; see CR-01 in
    # VERIFICATION.md for the security rationale.
    redis_client.setex(replay_key, 90, "used")

    # 5. Delete session token — single-use enforcement (AUTH-06, D-11)
    redis_client.delete(f"session:{session_token}")

    # 6. Issue JWT access token (D-05, D-06)
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {
        "sub": str(user_id),   # D-05: user ID as string
        "email": user.email,   # D-05: email claim
        "exp": expire,         # D-05: expiration
    }
    access_token = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,  # D-06: explicit "HS256"
    )

    # 7. Issue opaque refresh token (256-bit, Redis-backed, 7-day TTL)
    refresh_token = secrets.token_urlsafe(32)
    ttl_seconds = int(settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    redis_client.setex(f"refresh:{refresh_token}", ttl_seconds, str(user_id))

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "refresh_token": refresh_token,
    }


# ---------------------------------------------------------------------------
# Token refresh with rotation (AUTH-07)
# ---------------------------------------------------------------------------

def refresh_access_token(
    old_refresh_token: str,
    db: Session,
    redis_client: redis.Redis,
) -> dict:
    """Rotate refresh token; issue new access token and new refresh token.

    Security:
    - Old refresh token validated via Redis lookup (opaque → cannot be forged).
    - New refresh token stored BEFORE old one deleted — reduces (but doesn't
      eliminate) the race condition window. Documented risk; acceptable for demo.
    - New access token uses same claims as login_totp (sub, email, exp).
    """
    # 1. Validate old refresh token
    user_id_bytes = redis_client.get(f"refresh:{old_refresh_token}")
    if not user_id_bytes:
        raise AuthenticationFailed()

    user_id = int(user_id_bytes)

    # 2. Verify user still exists
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise AuthenticationFailed()

    # 3. Issue new access token (D-05, D-06)
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {
        "sub": str(user_id),
        "email": user.email,
        "exp": expire,
    }
    new_access_token = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    # 4. Issue new refresh token and store it first (race condition mitigation)
    new_refresh_token = secrets.token_urlsafe(32)
    ttl_seconds = int(settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400)
    redis_client.setex(f"refresh:{new_refresh_token}", ttl_seconds, str(user_id))

    # 5. Invalidate old refresh token
    redis_client.delete(f"refresh:{old_refresh_token}")

    return {
        "access_token": new_access_token,
        "token_type": "bearer",
        "refresh_token": new_refresh_token,
    }


# ---------------------------------------------------------------------------
# Logout (AUTH-08)
# ---------------------------------------------------------------------------

def logout(refresh_token: str, redis_client: redis.Redis) -> dict:
    """Invalidate the refresh token immediately.

    Deleting the Redis key is idempotent — if the token has already expired
    or was already deleted, this is a no-op (no error raised).
    """
    redis_client.delete(f"refresh:{refresh_token}")
    return {"status": "logged_out"}
