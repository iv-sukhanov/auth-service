# Auth Service — Flow & Capabilities

## What This Service Does

A hardened two-factor authentication REST API. A user can only receive a JWT by passing **both** an Argon2id password check **and** a TOTP one-time code. This makes credential-stuffing, brute-force, and replay attacks ineffective by design.

**Stack:** Python 3.10+, FastAPI, SQLAlchemy 2.0 (sync), SQLite + Alembic, Redis, argon2-cffi, PyJWT, PyOTP

---

## Endpoints

| Method | Path | Auth Required | Description |
|--------|------|--------------|-------------|
| POST | `/auth/register` | No | Register new user, receive TOTP secret + QR |
| POST | `/auth/login/password` | No | Step 1: verify password → session token |
| POST | `/auth/login/totp` | Session token | Step 2: verify TOTP → JWT + refresh token |
| POST | `/auth/token/refresh` | Refresh token | Rotate refresh token, get new JWT |
| POST | `/auth/logout` | Refresh token | Revoke refresh token |
| GET | `/auth/me` | JWT (Bearer) | Return authenticated user's profile |
| GET | `/health` | No | SQLite + Redis connectivity check |

---

## Authentication Flows

### Registration

```
Client                              Server
  |                                   |
  |-- POST /auth/register ----------->|
  |   { email, password }             |
  |                                   |-- Hash password (Argon2id ~50ms)
  |                                   |-- Check duplicate email
  |                                   |-- Generate TOTP secret (base32)
  |                                   |-- Build otpauth:// URI
  |                                   |-- Render QR code PNG → base64
  |                                   |-- INSERT user row (SQLite)
  |<-- 200 { totp_secret,            |
  |          totp_uri, totp_qr } -----|
  |                                   |
  |  [User scans QR into authenticator app]
```

**Returned data:** `totp_secret` (raw base32), `totp_uri` (otpauth://), `totp_qr` (base64 PNG).

---

### Two-Step Login

#### Step 1 — Password Verification → Session Token

```
Client                              Server
  |                                   |
  |-- POST /auth/login/password ----->|
  |   { email, password }             |
  |                                   |-- [Rate limit: IP check]
  |                                   |-- [Rate limit: username check]
  |                                   |-- Lookup user by email
  |                                   |-- Argon2id verify password
  |                                   |-- Generate 256-bit session token
  |                                   |-- Redis SET session:{token} → user_id  TTL 300s
  |<-- 200 { session_token,          |
  |          expires_in: 300 } -------|
  |                                   |
  |  [On failure: record to rate-limit sets, return 401]
```

#### Step 2 — TOTP Verification → JWT + Refresh Token

```
Client                              Server
  |                                   |
  |-- POST /auth/login/totp --------->|
  |   { session_token, totp_code }    |
  |                                   |-- Redis GET session:{token} → user_id
  |                                   |-- Lookup user in DB
  |                                   |-- PyOTP.verify(totp_code, valid_window=1)
  |                                   |-- Redis EXISTS totp_used:{uid}:{code} → replay check
  |                                   |-- Redis SET totp_used:{uid}:{code}  TTL 90s
  |                                   |-- Redis DELETE session:{token}  (single-use)
  |                                   |-- Sign JWT (HS256, sub/email/exp claims)
  |                                   |-- Generate 256-bit refresh token
  |                                   |-- Redis SET refresh:{token} → user_id  TTL 7d
  |<-- 200 { access_token,           |
  |          token_type: "bearer",    |
  |          refresh_token } ---------|
  |                                   |
  |  [On any failure: 401 — same message regardless of which step failed]
```

---

### Token Refresh with Rotation

```
Client                              Server
  |                                   |
  |-- POST /auth/token/refresh ------>|
  |   { refresh_token }               |
  |                                   |-- Redis GET refresh:{old} → user_id
  |                                   |-- Verify user still exists in DB
  |                                   |-- Sign new JWT
  |                                   |-- Generate new refresh token
  |                                   |-- Redis SET refresh:{new}  (stored FIRST)
  |                                   |-- Redis DELETE refresh:{old}
  |<-- 200 { access_token,           |
  |          refresh_token } ---------|
```

New refresh token is written before old one is deleted to mitigate race conditions.

---

### Logout

```
Client                              Server
  |                                   |
  |-- POST /auth/logout ------------->|
  |   { refresh_token }               |
  |                                   |-- Redis DELETE refresh:{token}
  |<-- 200 { status: "logged_out" } --|
```

Always returns 200. Deleting an already-expired key is a no-op.

---

### Protected Endpoint Access

```
Client                              Server
  |                                   |
  |-- GET /auth/me ------------------->|
  |   Authorization: Bearer {JWT}     |
  |                                   |-- Extract token (HTTPBearer)
  |                                   |-- jwt.decode(algorithms=["HS256"])
  |                                   |-- Validate signature + expiration
  |                                   |-- Extract sub (user_id) from claims
  |                                   |-- Lookup user in DB
  |<-- 200 { id, email,             |
  |          created_at, totp_secret }|
```

---

## Redis Key Inventory

| Key Pattern | Type | Value | TTL | Purpose |
|-------------|------|-------|-----|---------|
| `session:{token}` | String | `user_id` | 300s | Link password-verified state to user before TOTP |
| `refresh:{token}` | String | `user_id` | 7 days | Opaque revocable refresh token |
| `totp_used:{uid}:{code}` | String | `"used"` | 90s | Prevent TOTP code replay within valid window |
| `rl:ip:{ip}` | Sorted Set | timestamps | sliding | Per-IP failed login count (sliding window) |
| `rl:user:{email}` | Sorted Set | timestamps | sliding | Per-username failed login count (sliding window) |

---

## Rate Limiting

Two independent sliding-window rate limiters run on `POST /auth/login/password`:

- **Per-IP:** keyed on client IP address
- **Per-username:** keyed on normalized email

**Algorithm:**
1. Prune entries older than the window (`ZREMRANGEBYSCORE`)
2. Count survivors (`ZCARD`)
3. Block if count ≥ `RATE_LIMIT_MAX_ATTEMPTS` (default 5)
4. On failure: add nanosecond-precision entry to both sets, reset TTL

**Config:**
```
RATE_LIMIT_MAX_ATTEMPTS=5    # failures before lockout
RATE_LIMIT_WINDOW_SECONDS=60 # sliding window duration
```

**Response on lockout:**
```json
{ "detail": "Too many failed login attempts. Try again later." }
```
HTTP 429 with `Retry-After: 60` header.

---

## Security Layers

### Password Hashing
- **Algorithm:** Argon2id, RFC 9106 LOW_MEMORY profile (`time_cost=3, memory_cost=65536, parallelism=4`)
- Hash computed before DB lookups to prevent timing oracle on unknown emails
- Benchmarked at startup; raises `RuntimeError` if hash time falls outside 40–100ms

### TOTP
- **Library:** PyOTP (HMAC-SHA1, 30s time steps)
- `valid_window=1` accepts ±30s clock drift
- Replay prevented by Redis key `totp_used:{uid}:{code}` with 90s TTL (spans all accepted windows)
- Constant-time comparison built into `PyOTP.verify()`

### JWT
- **Algorithm:** HS256, explicitly validated — header `alg` claim is never trusted
- **Claims:** `sub` (user ID), `email`, `exp`
- Access token TTL: 15 minutes (configurable)

### Enumeration Prevention
| Scenario | Response |
|----------|----------|
| Email not found | 401 "Invalid email or password" |
| Password wrong | 401 "Invalid email or password" |
| Session token invalid | 401 "Invalid session token or TOTP code" |
| TOTP code wrong | 401 "Invalid session token or TOTP code" |
| JWT expired | 401 "Invalid token" |
| JWT signature invalid | 401 "Invalid token" |
| User deleted mid-session | 401 "Invalid token" |

### Other Measures
- All DB queries use SQLAlchemy ORM (parameterized — no SQL injection)
- SQLite WAL mode (`PRAGMA journal_mode=WAL`) for concurrent write safety
- Refresh token revocation is immediate (stored in Redis, deleted on logout/rotation)

---

## Database Schema

**Table: `users`**

| Column | Type | Constraints |
|--------|------|-------------|
| `id` | INTEGER | PK, autoincrement |
| `email` | VARCHAR(255) | NOT NULL, UNIQUE, indexed |
| `password_hash` | VARCHAR(255) | NOT NULL |
| `totp_secret` | VARCHAR(64) | NOT NULL |
| `created_at` | DATETIME | NOT NULL, default CURRENT_TIMESTAMP |

Managed by Alembic. Apply with `alembic upgrade head`.

---

## Configuration

All settings loaded from `.env` (copy `.env.example`):

```env
# Required
DATABASE_URL=sqlite:///./auth.db
REDIS_URL=redis://localhost:6379/0
JWT_SECRET_KEY=<256-bit hex string>

# Optional — defaults shown
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=7
RATE_LIMIT_MAX_ATTEMPTS=5
RATE_LIMIT_WINDOW_SECONDS=60
```

---

## Application Structure

```
app/
├── main.py                  # FastAPI app, lifespan, health check
├── auth/
│   ├── router.py            # HTTP endpoint definitions
│   ├── service.py           # Auth business logic
│   ├── schemas.py           # Pydantic request/response models
│   └── dependencies.py      # JWT extraction (get_current_user)
├── rate_limit/
│   ├── service.py           # Sliding-window rate limit logic
│   └── dependencies.py      # require_not_rate_limited guard
├── core/
│   ├── config.py            # Pydantic settings singleton
│   └── dependencies.py      # get_db(), get_redis()
├── db/
│   └── session.py           # SQLAlchemy engine + session factory
└── models/
    └── user.py              # User ORM model
```

**Request lifecycle:**
1. FastAPI router matches path, applies dependency chain
2. Dependencies inject DB session, Redis client, rate-limit guard, JWT auth as needed
3. Router handler calls service function(s)
4. Service performs DB + Redis operations, raises typed exceptions on failure
5. Router maps exceptions to HTTP status codes and returns Pydantic response model

---

## Health Check

`GET /health` checks both backing services and returns:

```json
{
  "status": "ok",
  "db": "ok",
  "redis": "ok"
}
```

Always HTTP 200 (degraded state is reported in body, not via 5xx).
