# Secure Authentication Service

A hardened two-factor authentication REST API built as a university group project. Users obtain a JWT only by passing both an **Argon2id password check** and a **TOTP code** — making credential-stuffing, brute-force, and replay attacks ineffective.

**Team:** Maksim Verevkin, Ivan Sukhanov, Konstantinos Trimikliniotis, Dmitrii Agafonov, Ariana Mukhametova

---

## Stack

| Component | Library | Version |
|-----------|---------|---------|
| Web framework | FastAPI | 0.136.1 |
| ASGI server | Uvicorn | 0.46.0 |
| ORM | SQLAlchemy | 2.0 |
| Migrations | Alembic | 1.18.4 |
| Database | SQLite (WAL mode) | — |
| Cache / session store | Redis (sync) | 7.4.0 |
| Password hashing | argon2-cffi (Argon2id) | 25.1.0 |
| JWT | PyJWT | 2.12.1 |
| TOTP | PyOTP | 2.9.0 |
| Config | pydantic-settings | 2.14.1 |

---

## Running the Service

### Prerequisites

- Python 3.10+
- Redis (local or Docker)

```bash
# Start Redis with Docker
docker run -d -p 6379:6379 redis:latest

# Or on WSL / Linux
redis-server
```

### Setup

```bash
# 1. Install dependencies
pip install -e .

# 2. Copy and configure environment
cp .env.example .env
# Edit .env — at minimum, set JWT_SECRET_KEY:
#   python -c "import secrets; print(secrets.token_hex(32))"

# 3. Run the database migration (creates auth.db with the users table)
alembic upgrade head

# 4. Start the server
uvicorn app.main:app --reload
```

On startup the service:
1. Connects to Redis
2. Benchmarks Argon2id — **must complete in 40–100 ms** (RFC 9106 LOW_MEMORY). The server refuses to start if the hardware is outside this range.
3. Stores the configured `PasswordHasher` for all subsequent requests.

### Interactive API docs

Once the server is running, open:

- **Swagger UI** — `http://localhost:8000/docs`
- **ReDoc** — `http://localhost:8000/redoc`
- **OpenAPI JSON** — `http://localhost:8000/openapi.json`

---

## Environment Variables

All settings are loaded from `.env` (see `.env.example`):

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite:///./auth.db` | SQLite file path |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection URL |
| `JWT_SECRET_KEY` | *(required)* | HS256 signing key — generate with `secrets.token_hex(32)` |
| `JWT_ALGORITHM` | `HS256` | JWT algorithm — hardcoded, never derived from token header |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | JWT access token TTL |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Redis-backed refresh token TTL |
| `RATE_LIMIT_MAX_ATTEMPTS` | `5` | Failed login attempts before 429 (per IP and per username) |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Sliding window duration in seconds |

---

## Endpoints

### System

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/health` | None | Returns SQLite and Redis connectivity status |
| `GET` | `/docs` | None | Swagger UI (interactive API docs) |
| `GET` | `/redoc` | None | ReDoc documentation |

### Authentication (`/auth`)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/auth/register` | None | Register a new user — returns TOTP secret and QR code |
| `POST` | `/auth/login/password` | None | Step 1: verify password → receive a temporary session token |
| `POST` | `/auth/login/totp` | None | Step 2: verify TOTP code → receive JWT access token + refresh token |
| `POST` | `/auth/token/refresh` | None | Rotate refresh token — issues new access + refresh tokens, invalidates old refresh token |
| `POST` | `/auth/logout` | None | Invalidate a refresh token immediately |
| `GET` | `/auth/me` | Bearer JWT | Return the authenticated user's profile |

#### Login flow (two steps required)

```
POST /auth/login/password  {"email": "...", "password": "..."}
  → {"session_token": "<256-bit random token, 5-min TTL>"}

POST /auth/login/totp      {"session_token": "...", "totp_code": "123456"}
  → {"access_token": "<JWT, 15-min TTL>", "refresh_token": "<opaque, 7-day TTL>"}
```

---

## Database

### Storage engine

SQLite with **WAL (Write-Ahead Logging) mode** enabled on every connection via a SQLAlchemy event listener. WAL mode allows concurrent reads alongside writes without blocking, which is important for a multi-threaded FastAPI app using a sync connection pool.

### Schema management

The schema is managed exclusively through **Alembic migrations** — `metadata.create_all()` is never called. The single migration (`alembic/versions/0001_initial_schema.py`) creates the `users` table:

| Column | Type | Constraints |
|--------|------|-------------|
| `id` | INTEGER | Primary key, auto-increment |
| `email` | VARCHAR(255) | Unique, indexed, not null |
| `password_hash` | VARCHAR(255) | Argon2id PHC string, not null |
| `totp_secret` | VARCHAR(64) | Base32 TOTP seed, not null |
| `created_at` | DATETIME | Server default `now()`, not null |

Passwords are stored as full **Argon2id PHC strings** (includes algorithm, parameters, salt, and hash). The salt is unique per user and generated by argon2-cffi automatically — there is no separate salt column.

### Redis data model

Redis is used as a short-lived session and rate-limit store — nothing persisted there is source-of-truth:

| Key pattern | Type | TTL | Purpose |
|-------------|------|-----|---------|
| `session:<token>` | String | 5 min | Temporary login session (step 1 → step 2) |
| `totp_used:<user_id>:<period>` | String | 30 s | TOTP replay prevention (one use per 30-second window) |
| `refresh:<token>` | String | 7 days | Refresh token store (maps token → user_id) |
| `rl:ip:<ip>` | Sorted Set | 60 s | Per-IP failed login counter (sliding window) |
| `rl:user:<email>` | Sorted Set | 60 s | Per-username failed login counter (sliding window) |

---

## Security Design

| Threat | Mitigation |
|--------|-----------|
| Credential stuffing / brute force | Rate limiting: 5 failed attempts per 60-second sliding window, tracked per IP and per username independently. Exceeding either returns `429 Too Many Requests` with `Retry-After` header. |
| Password compromise | Argon2id with RFC 9106 LOW_MEMORY profile (64 MiB memory, 3 iterations, parallelism 4). Unique salt per user. Benchmarked at startup. |
| TOTP replay | Each code is single-use within its 30-second window. Redis key written before JWT issuance — a failed token issue still consumes the code. |
| Session hijacking | Two-step temporal separation: temporary session token is deleted from Redis immediately on TOTP success. |
| Email enumeration | All auth failures return identical `401 {"detail": "Invalid email or password"}` — no signal about whether the email exists or which factor failed. |
| JWT algorithm confusion | Algorithm hardcoded to `HS256` in settings — never read from the token header. |
| Timing attacks on TOTP | `hmac.compare_digest()` used for all secret comparisons. |
