# Service Internals

This document explains how the service works from the inside — the user flow, what each endpoint does step by step, what data is written or read at each stage, and the reasoning behind the session and token design.

---

## Overview of the authentication model

A client needs to prove two independent things to receive a JWT:

1. **They know the password** — verified with Argon2id against a hash stored in SQLite.
2. **They hold the TOTP device** — verified with a time-based one-time code that can only be used once.

Neither factor alone is enough. This means a stolen password database is useless without the TOTP device, and a stolen TOTP code is useless without the password. The two checks are separated into two HTTP requests on purpose — there is a temporary **session token** that bridges them, acting as proof that step 1 was passed before step 2 is allowed to proceed.

---

## Data stores at a glance

**SQLite (`auth.db`) — permanent storage**

One table: `users`. Records are written only at registration. Never modified after that.

| Column | Stores |
|--------|--------|
| `id` | Auto-increment integer primary key |
| `email` | Lowercase email address, unique, indexed |
| `password_hash` | Full Argon2id PHC string (includes algorithm, parameters, salt, hash — all in one string) |
| `totp_secret` | Base32-encoded TOTP seed, 16 characters |
| `created_at` | UTC timestamp set by the database at insert time |

**Redis — short-lived state only**

Nothing in Redis is source-of-truth. All keys expire automatically. If Redis is wiped, users can re-authenticate from scratch — they just lose active sessions and refresh tokens.

| Key | Value | TTL | Written by | Read/deleted by |
|-----|-------|-----|-----------|-----------------|
| `session:<token>` | `str(user_id)` | 300 s (5 min) | `login_password` | `login_totp` |
| `totp_used:<user_id>:<code>` | `"used"` | 90 s | `login_totp` | `login_totp` (existence check) |
| `refresh:<token>` | `str(user_id)` | 604800 s (7 days) | `login_totp`, `refresh_access_token` | `refresh_access_token`, `logout` |
| `rl:ip:<ip>` | Sorted set of failure timestamps | 60 s (reset on each write) | `record_failure` | `check_ip_rate_limit` |
| `rl:user:<email>` | Sorted set of failure timestamps | 60 s (reset on each write) | `record_failure` | `check_username_rate_limit` |

---

## Endpoint internals

### `GET /health`

**Purpose:** Liveness and readiness probe.

**What happens:**
1. FastAPI injects a SQLite session (`get_db`) and a Redis client (`get_redis`).
2. Issues `SELECT 1` on the SQLite session to confirm database connectivity.
3. Issues `PING` on the Redis client.
4. Returns HTTP 200 always — `status` is `"ok"` if both pass, `"degraded"` if either fails.

**Database interactions:** One read-only `SELECT 1` — no rows touched.  
**Redis interactions:** One `PING`.  
**Nothing written.**

---

### `POST /auth/register`

**Request body:** `{"email": "user@example.com", "password": "plaintext"}`

**What happens, in order:**

1. **Argon2id hash computed first.** The password is hashed *before* the duplicate-email check. This is intentional: if the email exists, the hash is discarded; if it doesn't, it's stored. Either way, the call takes ~50 ms of hashing time, making "email taken" and "new email" responses indistinguishable by timing (closes the timing oracle on registration).

2. **Duplicate email check.** `SELECT * FROM users WHERE email = ?`. If a row is found, raises `UserAlreadyExists` → HTTP 400 `"Email already registered"`.

3. **TOTP secret generated.** `pyotp.random_base32()` generates a 16-character base32 string (80 bits of entropy). A `pyotp.TOTP` object is constructed from it and `provisioning_uri()` produces the `otpauth://` URI that authenticator apps use. A QR code PNG is rendered from that URI and base64-encoded for embedding in frontends.

4. **User row inserted.** `INSERT INTO users (email, password_hash, totp_secret)`. A `db.flush()` assigns the auto-increment `id` without committing — the transaction commits when the request scope closes via `get_db()`.

5. **Response returned.** The plaintext `totp_secret`, the `otpauth://` URI, and the base64 QR PNG are returned. **This is the only time the TOTP secret is delivered to the client.** The user must scan the QR or save the secret now and add it to an authenticator app (Google Authenticator, Authy, etc.).

**Database interactions:**
- `SELECT` — duplicate check
- `INSERT` — new user row

**Redis interactions:** None.

**Response shape:**
```json
{
  "email": "user@example.com",
  "totp_secret": "BASE32STRING",
  "totp_uri": "otpauth://totp/example.com:user%40example.com?...",
  "totp_qr": "<base64 PNG>"
}
```

---

### `POST /auth/login/password` — Step 1 of 2

**Request body:** `{"email": "user@example.com", "password": "plaintext"}`

**What happens, in order:**

**Before the route body runs — rate limit pre-checks:**

1. FastAPI resolves `Depends(require_not_rate_limited)`. This fires the IP-based sliding window check:
   - Reads `rl:ip:<ip>` sorted set in Redis.
   - Prunes entries older than 60 seconds (`ZREMRANGEBYSCORE`).
   - Counts surviving entries (`ZCARD`).
   - If count ≥ 5, raises HTTP 429 with `Retry-After: 60` immediately — the route body never runs.

**Inside the route body:**

2. **Email normalized.** `body.email.lower()` — all subsequent lookups and Redis keys use the lowercase form to prevent a case-variation bypass (e.g., `User@Example.com` and `user@example.com` resolve to the same rate-limit key).

3. **Per-username rate limit check.** The email-based check must happen inside the route body because the request body is not accessible inside a plain `Depends()` function:
   - Reads `rl:user:<email>` sorted set.
   - Same prune + count logic.
   - If count ≥ 5, raises HTTP 429.

4. **User lookup.** `SELECT * FROM users WHERE email = ?`. If no row, raises `AuthenticationFailed` → HTTP 401 `"Invalid email or password"`. No hint about whether the email exists.

5. **Argon2id verification.** `hasher.verify(user.password_hash, password)` — the stored PHC string is self-describing (contains the salt, parameters, and hash), so no extra data is needed. If the password is wrong, raises `AuthenticationFailed`.

6. **On failure (step 4 or 5):** `record_failure(ip, email, r)` is called before the 401 is raised. This writes a timestamped entry to both `rl:ip:<ip>` and `rl:user:<email>` sorted sets (`ZADD` + `EXPIRE`). Each member is `str(time.time_ns())` — nanosecond precision prevents two failures in the same millisecond from overwriting each other (which would cause the counter to undercount).

7. **Session token issued.** `secrets.token_urlsafe(32)` — 32 bytes = 256 bits of URL-safe random. Stored in Redis: `SET session:<token> <user_id> EX 300`. The token lives for exactly 5 minutes.

**Database interactions:**
- `SELECT` — user lookup by email

**Redis interactions (on success):**
- `ZREMRANGEBYSCORE` + `ZCARD` on `rl:ip:<ip>` (pre-check)
- `ZREMRANGEBYSCORE` + `ZCARD` on `rl:user:<email>` (inline check)
- `SETEX session:<token> 300 <user_id>` (write session)

**Redis interactions (on failure):**
- Same two rate-limit reads
- `ZADD` + `EXPIRE` on both `rl:ip:<ip>` and `rl:user:<email>` (record failure)

**Response shape:**
```json
{
  "session_token": "randomurlsafestring43chars",
  "expires_in": 300
}
```

---

### `POST /auth/login/totp` — Step 2 of 2

**Request body:** `{"session_token": "...", "totp_code": "123456"}`

**What happens, in order:**

1. **Session token lookup.** `GET session:<token>` from Redis. If missing or expired, raises `AuthenticationFailed` → HTTP 401 `"Invalid session token or TOTP code"`. The 5-minute TTL is enforced entirely by Redis — no application-level timestamp needed.

2. **User lookup.** `SELECT * FROM users WHERE id = ?` using the `user_id` stored in Redis. If no row (deleted user), raises `AuthenticationFailed`.

3. **TOTP verification.** `pyotp.TOTP(user.totp_secret).verify(totp_code, valid_window=1)`. The `valid_window=1` tolerates ±1 step (±30 seconds) of clock drift between the server and the authenticator app. PyOTP performs the constant-time comparison internally. If the code is wrong, raises `AuthenticationFailed`.

4. **Replay check.** `EXISTS totp_used:<user_id>:<totp_code>` — if the key exists, this code has already been used within its validity window. Raises `AuthenticationFailed`.

5. **Replay key written — before tokens are issued.** `SETEX totp_used:<user_id>:<totp_code> 90 "used"`. The TTL is 90 seconds (not 30) because `valid_window=1` means a code is valid across up to three 30-second windows. Writing this key *before* issuing tokens ensures that even if token issuance fails (e.g., Redis crash mid-function), the code is already consumed and cannot be retried.

6. **Session token deleted.** `DEL session:<session_token>`. Single-use enforcement — the session token is gone immediately after TOTP succeeds. A replay of the same session token at step 2 would have failed at step 1 anyway, but deletion ensures no ambiguity.

7. **JWT access token issued.** `jwt.encode(payload, JWT_SECRET_KEY, algorithm="HS256")`. The algorithm is hardcoded — never read from the token header. Payload:
   - `sub`: `str(user_id)`
   - `email`: user's email
   - `exp`: `now + 15 minutes` (UTC)

8. **Refresh token issued.** Another `secrets.token_urlsafe(32)`. Stored: `SETEX refresh:<token> 604800 <user_id>`. Opaque to the client — it cannot be decoded to extract the user ID.

**Database interactions:**
- `SELECT` — user lookup by ID (step 2)

**Redis interactions:**
- `GET session:<token>` (validate session)
- `EXISTS totp_used:<user_id>:<code>` (replay check)
- `SETEX totp_used:<user_id>:<code> 90 "used"` (mark code used)
- `DEL session:<token>` (consume session)
- `SETEX refresh:<token> 604800 <user_id>` (store refresh token)

**Response shape:**
```json
{
  "access_token": "<JWT>",
  "token_type": "bearer",
  "refresh_token": "randomurlsafestring43chars"
}
```

---

### `POST /auth/token/refresh`

**Request body:** `{"refresh_token": "..."}`

**What happens:**

1. **Refresh token lookup.** `GET refresh:<token>` — validates that the token exists and retrieves the `user_id`. If missing or expired, raises `AuthenticationFailed` → HTTP 401.

2. **User lookup.** `SELECT * FROM users WHERE id = ?` — confirms the account still exists.

3. **New access token issued.** Same JWT construction as step 2 of login (same payload shape, same 15-minute TTL).

4. **New refresh token stored first.** `SETEX refresh:<new_token> 604800 <user_id>`. The new token is stored *before* the old one is deleted to narrow the race-condition window: a crash between delete and store would leave the user logged out, whereas a crash between store and delete leaves two valid tokens briefly (the old one expires or is cleaned up on next use).

5. **Old refresh token deleted.** `DEL refresh:<old_token>`. The old token is now invalid — presenting it again will fail at step 1.

**Database interactions:**
- `SELECT` — user lookup by ID

**Redis interactions:**
- `GET refresh:<old_token>`
- `SETEX refresh:<new_token> 604800 <user_id>`
- `DEL refresh:<old_token>`

**Response shape:**
```json
{
  "access_token": "<new JWT>",
  "token_type": "bearer",
  "refresh_token": "<new opaque token>"
}
```

---

### `POST /auth/logout`

**Request body:** `{"refresh_token": "..."}`

**What happens:**

1. `DEL refresh:<token>` on Redis. No validation — the delete is a no-op if the key doesn't exist or has already expired. Always returns HTTP 200.

**Database interactions:** None.  
**Redis interactions:** `DEL refresh:<token>`.

**Response shape:** `{"status": "logged_out"}`

---

### `GET /auth/me`

**Headers:** `Authorization: Bearer <access_token>`

**What happens:**

1. FastAPI's `HTTPBearer` extractor parses the `Authorization` header. If missing or malformed, returns HTTP 401 automatically.

2. `jwt.decode(token, JWT_SECRET_KEY, algorithms=["HS256"])` — the algorithm list is explicit and never derived from the token's own header (prevents algorithm-confusion attacks). If the signature is invalid or the token is expired, raises HTTP 401 `"Invalid token"`.

3. `sub` claim extracted from the payload. This is `str(user_id)`, cast to `int`.

4. **User lookup.** `SELECT * FROM users WHERE id = ?`. If no row (account deleted after token was issued), raises HTTP 401 — not 404, to avoid revealing that the token was cryptographically valid.

5. **User data returned.** The ORM object is mapped to the response schema.

**Database interactions:**
- `SELECT` — user lookup by ID

**Redis interactions:** None — JWTs are stateless. The server does not store or look up access tokens. Validity is proven entirely by the signature and the `exp` claim.

**Response shape:**
```json
{
  "id": 1,
  "email": "user@example.com",
  "created_at": "2026-05-12T14:30:00"
}
```

---

## The session token explained

The session token is the bridge between the two login steps. Here is its full lifecycle:

```
POST /auth/login/password
  → secrets.token_urlsafe(32)           # 32 bytes = 256 bits, URL-safe base64
  → SETEX session:<token> 300 <user_id>  # stored in Redis, 5-minute TTL
  → returned to client

client holds token for up to 5 minutes, submits TOTP code

POST /auth/login/totp
  → GET session:<token>                  # look up user_id
  → TOTP verified
  → SETEX totp_used:... 90 "used"
  → DEL session:<token>                  # token consumed, unusable again
  → JWT + refresh token issued
```

**Why a separate token instead of sending email + TOTP together?**

Separating the two factors in time means:
- The TOTP code is never sent in the same request as the password. An attacker who intercepts request 1 gets a session token, not a TOTP code.
- The session token has a 5-minute TTL — the user must complete step 2 quickly. A stolen session token is worthless without the TOTP device.
- The session token is single-use and deleted immediately after TOTP success.

**What the token actually is:**

`secrets.token_urlsafe(32)` generates 32 bytes from `os.urandom()` and encodes them as URL-safe base64. The result is approximately 43 characters. It has no structure — it cannot be decoded to reveal the user ID or any other information. It is just a random lookup key.

---

## JWT access token structure

The JWT is issued at the end of step 2 and used to authenticate `GET /auth/me` (and any other protected routes added later).

**Header:**
```json
{"alg": "HS256", "typ": "JWT"}
```

**Payload:**
```json
{
  "sub": "1",
  "email": "user@example.com",
  "exp": 1747065300
}
```

- `sub` — subject claim, holds `str(user_id)`. The integer is stringified per convention.
- `email` — included for convenience so protected routes don't need an extra DB lookup just to display the email.
- `exp` — Unix timestamp 15 minutes in the future. PyJWT enforces this automatically on decode.

**Signature:** HMAC-SHA256 of `base64url(header) + "." + base64url(payload)` using `JWT_SECRET_KEY`. The server never trusts the `alg` field from the token header — the algorithm is always specified explicitly as `["HS256"]` in the `jwt.decode()` call.

**Stateless:** The server stores no record of issued access tokens in Redis or SQLite. Verification is done entirely by checking the signature and the `exp` claim. This means access tokens cannot be individually revoked — they are valid until they expire. The 15-minute TTL keeps the exposure window short; the refresh token provides the long-lived session.

---

## Rate limiting internals

Rate limiting applies only to `POST /auth/login/password`. Other endpoints are not rate-limited.

**Two independent sliding windows run in parallel:**

- **Per-IP window** (`rl:ip:<ip>`) — blocks an IP address that has generated too many failures regardless of which accounts were targeted.
- **Per-username window** (`rl:user:<email>`) — blocks attempts against a specific account regardless of which IP they originate from.

Either window triggering causes a 429. Both must be under the threshold for the request to proceed.

**How the sliding window works:**

Redis sorted sets are used where the *score* is a millisecond Unix timestamp and the *member* is a nanosecond timestamp string (unique per entry).

On each `record_failure`:
```
ZADD rl:ip:<ip>  {str(time.time_ns()): now_ms}
EXPIRE rl:ip:<ip> 60
```

On each check:
```
ZREMRANGEBYSCORE rl:ip:<ip> -inf (now_ms - 60000)   # prune old entries
ZCARD rl:ip:<ip>                                      # count survivors
```

`ZREMRANGEBYSCORE` with `-inf` as the lower bound removes all entries whose score (timestamp) is older than the 60-second window. `ZCARD` then returns only the count of entries within the last 60 seconds. If that count is ≥ 5, the request is blocked.

This is a true sliding window — it doesn't reset at fixed intervals (which would allow a burst of 5 attempts just before a reset and 5 more just after). Every check prunes entries that have aged out and counts only what remains.

**Why nanosecond members:**

If two failures arrive in the same millisecond, a ZADD with `score = now_ms` would find an existing member with the same score and update it in place instead of adding a new entry. ZCARD would then count 1 instead of 2. Using `str(time.time_ns())` as the member ensures each failure is a distinct sorted-set entry even under concurrent load.

---

## Complete user flow

```
REGISTRATION
  Client → POST /auth/register
         ← totp_secret, totp_uri, totp_qr
  [User scans QR code in authenticator app]

LOGIN
  Client → POST /auth/login/password   {email, password}
         ← session_token (valid 5 min)

  Client → POST /auth/login/totp       {session_token, totp_code}
         ← access_token (JWT, 15 min), refresh_token (7 days)

AUTHENTICATED REQUEST
  Client → GET /auth/me                Authorization: Bearer <access_token>
         ← {id, email, created_at}

TOKEN RENEWAL (before or after access token expires)
  Client → POST /auth/token/refresh    {refresh_token}
         ← new access_token, new refresh_token
           [old refresh_token is now invalid]

LOGOUT
  Client → POST /auth/logout           {refresh_token}
         ← {"status": "logged_out"}
           [refresh_token deleted from Redis immediately]
```

---

## Startup behaviour

On `uvicorn app.main:app --reload` the `lifespan` function runs before any requests are accepted:

1. **Redis connection** — `redis.Redis.from_url(REDIS_URL)` creates a thread-safe connection pool. Stored on `app.state.redis`, shared across all requests.

2. **Argon2id benchmark** — three consecutive hashes of a dummy string using the RFC 9106 LOW_MEMORY profile (64 MiB, 3 iterations, parallelism 4). The average must be between 40 ms and 100 ms. Outside that range the server raises `RuntimeError` and refuses to start. This ensures the hashing parameters are actually hard on the deployment hardware and that the server is not accidentally running with degraded crypto strength.

3. **PasswordHasher stored** — the configured `PasswordHasher` instance is stored on `app.state.argon2_hasher`. Route handlers retrieve it from `request.app.state.argon2_hasher` instead of re-instantiating on every request.

On shutdown: `app.state.redis.close()` releases the Redis connection pool; `engine.dispose()` releases the SQLAlchemy connection pool.
