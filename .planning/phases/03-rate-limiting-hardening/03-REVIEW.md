---
phase: 03-rate-limiting-hardening
reviewed: 2026-05-12T00:00:00Z
depth: deep
files_reviewed: 4
files_reviewed_list:
  - app/core/config.py
  - app/rate_limit/service.py
  - app/rate_limit/dependencies.py
  - app/auth/router.py
findings:
  critical: 3
  warning: 4
  info: 2
  total: 9
status: issues_found
---

# Phase 3: Code Review Report

**Reviewed:** 2026-05-12
**Depth:** deep
**Files Reviewed:** 4
**Status:** issues_found

## Summary

Phase 3 adds a Redis sorted-set sliding-window rate limiter to `POST /auth/login/password`. The core algorithm (ZREMRANGEBYSCORE → ZCARD → block) is correctly implemented. The two-key split (per-IP in a FastAPI dependency, per-username inline in the route) is a sound architectural choice. Email normalization, the `request.client` None guard, and the `except HTTPException: raise` passthrough are all correctly applied.

Three critical issues were identified: (1) the `totp_secret` field is returned in the `/me` endpoint — an existing design decision that is a security vulnerability in a 2FA service; (2) the `Retry-After` header always returns the full window duration rather than actual remaining seconds, violating RFC 6585 and potentially locking compliant clients out longer than intended; (3) the `/login/totp` endpoint has no rate limiting, leaving TOTP brute force completely unconstrained once a session token is obtained. Four warnings cover EXPIRE-based indefinite lockout, a dual `time.time_ns()` call inconsistency, missing TOTP code format validation, and an unvalidated upper bound on config values.

---

## Critical Issues

### CR-01: `totp_secret` Exposed Plaintext in `/me` Response

**File:** `app/auth/router.py:223-228` / `app/auth/schemas.py:51-55`
**Issue:** The `get_me` endpoint returns `current_user.totp_secret` (the raw base32 TOTP seed) in every authenticated `/me` response. Any attacker who obtains a valid JWT — via token theft, a compromised access token log, or a future JWT vulnerability — can immediately extract the TOTP seed and bypass the second factor permanently. This defeats the core security value of the service ("a user can only obtain a valid JWT by passing both Argon2id password check and a TOTP code"). The TOTP seed is equivalent to the second factor itself; exposing it post-authentication negates the 2FA guarantee.

This field appears to have been included "per D-03" (the spec requires returning the secret at registration so the user can configure their authenticator app). Returning it on every `/me` call thereafter is not required by that spec decision.

**Fix:** Remove `totp_secret` from `MeResponse` and from the `get_me` route. The secret is only needed once — at registration — and is already returned by `POST /register`. If re-provisioning is required, it should be a separate authenticated action, not a field on every profile fetch.

```python
# app/auth/schemas.py — remove totp_secret from MeResponse
class MeResponse(BaseModel):
    id: int
    email: str
    created_at: str

# app/auth/router.py — remove totp_secret from the return value
return schemas.MeResponse(
    id=current_user.id,
    email=current_user.email,
    created_at=current_user.created_at.isoformat(),
)
```

---

### CR-02: `Retry-After` Header Always Returns Full Window Duration, Not Remaining Seconds

**File:** `app/rate_limit/dependencies.py:50-52` and `app/auth/router.py:87-90`
**Issue:** Both 429 responses set `Retry-After` to `str(settings.RATE_LIMIT_WINDOW_SECONDS)` — a fixed string (e.g., `"60"`). RFC 6585 §4 specifies that `Retry-After` should be the number of seconds the client should wait before retrying. A client rate-limited at second 59 of a 60-second window is told to wait 60 more seconds instead of ~1 second. Conversely, a client rate-limited at second 1 is told to wait 60 seconds but could actually retry at second 61 — correct in that case only. The header is therefore systematically wrong for all non-zero elapsed windows.

For a 2FA service this matters: a legitimate user who mistyped their password 5 times at 11:59 is blocked until 12:00 (1 second) but the header tells their password manager or mobile app to retry at 13:00 (61 seconds from now), causing an unnecessary 60-second user-visible delay.

**Fix:** Compute the remaining seconds from the oldest surviving entry in the sorted set and use that as the `Retry-After` value. A simpler but acceptable approximation is to use the score of the minimum (oldest) entry:

```python
# In check_ip_rate_limit and check_username_rate_limit, also return the
# earliest entry's score so the caller can compute remaining time:

def check_ip_rate_limit(ip: str, r: redis.Redis) -> tuple[bool, int]:
    """Returns (is_blocked, retry_after_seconds)."""
    now_ms: int = time.time_ns() // 1_000_000
    cutoff_ms: int = now_ms - (settings.RATE_LIMIT_WINDOW_SECONDS * 1_000)
    ip_key = f"rl:ip:{ip}"

    r.zremrangebyscore(ip_key, "-inf", cutoff_ms)
    count: int = r.zcard(ip_key)
    if count >= settings.RATE_LIMIT_MAX_ATTEMPTS:
        # Score of oldest entry = ms timestamp of the earliest failure still in window
        oldest = r.zrange(ip_key, 0, 0, withscores=True)
        if oldest:
            oldest_ms = int(oldest[0][1])
            retry_after = max(
                1,
                (oldest_ms + settings.RATE_LIMIT_WINDOW_SECONDS * 1_000 - now_ms) // 1_000,
            )
        else:
            retry_after = settings.RATE_LIMIT_WINDOW_SECONDS
        return True, retry_after
    return False, 0
```

If a simpler fix is preferred, the fixed-value header should at least be documented as a known deviation from RFC 6585, not presented as a correct implementation of the `Retry-After` contract.

---

### CR-03: `/login/totp` Has No Rate Limiting — TOTP Brute Force Unprotected

**File:** `app/auth/router.py:125-155`
**Issue:** The `login_password` route is now rate-limited, but `login_totp` has no rate limiting at all. An attacker who obtains (or generates) a valid session token has a 5-minute window to make unlimited attempts against the TOTP endpoint. TOTP with `valid_window=1` accepts 3 consecutive 30-second codes (previous, current, next) — effectively 3 valid codes from a keyspace of 1,000,000. At 100 requests/second (entirely feasible against an unthrottled endpoint), all 1,000,000 codes can be tried in ~10 seconds, well within the 5-minute session TTL.

Phase 3 requirement D-04 states "Only `POST /auth/login/password` failures are counted" — this is an explicit design decision to exclude the TOTP route. However, this decision, combined with a 6-digit TOTP keyspace and a 5-minute session window, leaves a meaningful brute-force attack surface. This is flagged as a critical issue because the core security value proposition of the service is that both factors must be passed — the TOTP factor can be brute-forced if the attacker has a session token.

**Fix (minimal, within current architecture):** Add a per-session-token attempt counter in Redis with a low limit (e.g., 10 attempts):

```python
# In login_totp route, before calling service.login_totp():
attempt_key = f"totp_attempts:{body.session_token}"
attempts = r.incr(attempt_key)
if attempts == 1:
    r.expire(attempt_key, 300)  # Match session TTL
if attempts > 10:
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Too many TOTP attempts. Session invalidated.",
    )
```

If D-04 is maintained as an explicit exclusion and the risk is accepted for demo scope, this must be explicitly documented in the project's threat model, not left as a silent omission.

---

## Warnings

### WR-01: EXPIRE Resets TTL on Every Failure — Indefinite Lockout Under Active Attack

**File:** `app/rate_limit/service.py:106`
**Issue:** `record_failure` calls `r.expire(key, int(settings.RATE_LIMIT_WINDOW_SECONDS))` after every ZADD. This resets the TTL to the full window duration (60 seconds) on each failure. An attacker making one failed attempt every 59 seconds will keep the Redis key alive indefinitely — the key never expires while the attacker is active. Meanwhile, a legitimate user whose account is being targeted is permanently locked out as long as the attacker keeps probing.

The intended behavior is that the sliding window expires naturally: once no failures have occurred for `RATE_LIMIT_WINDOW_SECONDS`, the limit resets. With TTL reset on every attempt, the reset never happens under sustained attack.

**Fix:** Use `EXPIREAT` (absolute expiry) keyed to the oldest surviving entry rather than resetting to a fixed duration from now, or use `EXPIRE` only if the key did not already exist (NX flag on EXPIRE):

```python
# Option A: Only set EXPIRE if key is new (NX flag — redis-py 7.x supports expire with nx=True)
r.expire(key, int(settings.RATE_LIMIT_WINDOW_SECONDS), nx=True)

# Option B: Set EXPIREAT to (oldest_entry_score_ms + window_ms) / 1000
# This is more complex but more accurate.
```

Option A (NX) ensures the TTL is set once when the first failure occurs and then counts down. Subsequent failures add entries that will be pruned by ZREMRANGEBYSCORE when their score falls outside the window — the key TTL handles cleanup only after the last entry expires. This matches the intended sliding-window semantics.

---

### WR-02: Dual `time.time_ns()` Calls in `record_failure` — Score and Member Timestamp Inconsistency

**File:** `app/rate_limit/service.py:98-100`
**Issue:** `now_ms` and `member` are computed from two separate `time.time_ns()` calls:

```python
now_ms: int = time.time_ns() // 1_000_000   # call 1
member: str = str(time.time_ns())            # call 2
```

If the two calls straddle a millisecond boundary, the member's embedded nanosecond value represents a time in a *later* millisecond than the score. This is cosmetically inconsistent — the entry's score says "this failure happened at ms T" but the member name says "this failure happened at nanosecond T+N where T+N > T*1_000_000". The pruning logic uses scores only, so the functional impact on the sliding window is nil. The risk is that if any monitoring or debugging code tries to interpret member values as timestamps correlated with scores, it will see anomalies.

More practically: if the goal of using `time.time_ns()` as the member is uniqueness (the documented rationale), a single call to `time.time_ns()` should be used for both values:

**Fix:**
```python
now_ns: int = time.time_ns()
now_ms: int = now_ns // 1_000_000
member: str = str(now_ns)
```

This eliminates the dual-call inconsistency and is strictly more correct.

---

### WR-03: No Validation on `RATE_LIMIT_MAX_ATTEMPTS` and `RATE_LIMIT_WINDOW_SECONDS` — Zero or Negative Values Silently Break Rate Limiting

**File:** `app/core/config.py:31-32`
**Issue:** Both new settings fields have defaults but no lower-bound constraints. If an operator sets `RATE_LIMIT_MAX_ATTEMPTS=0`, `check_ip_rate_limit` and `check_username_rate_limit` will always return `True` (since `count >= 0` is always true), blocking every login attempt. If `RATE_LIMIT_WINDOW_SECONDS=0`, the cutoff equals `now_ms`, pruning all entries added at exactly now (edge case), and the EXPIRE TTL becomes 0 — which in Redis means the key is deleted immediately. Rate limiting would then never accumulate any failures. Both misconfiguration scenarios fail silently with no startup error.

**Fix:** Add Pydantic `Field` constraints:

```python
from pydantic import Field

RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=5, ge=1)
RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1)
```

Pydantic-settings will raise a `ValidationError` at startup if either value is zero or negative, catching the misconfiguration before any request is served.

---

### WR-04: `check_username_rate_limit` Uses Email Address as Redis Key Without Length Bounding

**File:** `app/rate_limit/service.py:71`
**Issue:** The Redis key is `f"rl:user:{email}"` where `email` is the lowercased value of `body.email`. The `LoginPasswordRequest` schema uses Pydantic's `EmailStr` which validates format but does not enforce a maximum length. RFC 5321 allows email addresses up to 320 characters; an adversary could craft a valid-format email address at the maximum length, causing Redis keys up to ~330 bytes. While Redis supports keys up to 512 MB, the concern is: an attacker who knows this endpoint stores a rate-limit entry for every email submitted can cause unbounded Redis key creation by submitting distinct high-length emails on each request (the IP check fires first, but after 5 IP-limit failures the IP is blocked — however from a different IP, each distinct long email creates a new Redis key).

This is a Redis memory exhaustion vector: each distinct email in `record_failure` creates a new sorted-set key with a 60-second TTL. With enough IPs (or by resetting the IP limit), an attacker can fill Redis with arbitrary keys.

**Fix:** Add a max-length constraint to the email field in `LoginPasswordRequest`, or truncate the email before using it as a Redis key:

```python
# app/auth/schemas.py
class LoginPasswordRequest(BaseModel):
    email: EmailStr = Field(..., max_length=254)  # RFC 5321 max
    password: str
```

Alternatively, hash the email before using it as a key component: `hashlib.sha256(email.encode()).hexdigest()[:32]` — produces a fixed-length key regardless of email length.

---

## Info

### IN-01: `settings` Import Added to `router.py` But Only Used for `Retry-After` String Formatting

**File:** `app/auth/router.py:7`
**Issue:** `from app.core.config import settings` was added in Phase 3 to support `str(settings.RATE_LIMIT_WINDOW_SECONDS)` in the inline 429 response header. This is correct usage. However, since `require_not_rate_limited` in `dependencies.py` also imports and uses `settings` directly for the same `Retry-After` value, both locations independently read the same setting. This is not a bug — both imports are valid singletons — but it means if the `Retry-After` semantics are fixed (per CR-02), both locations must be updated. A single helper function or constant would reduce the coupling.

**Fix:** Low priority. If CR-02 is addressed by centralizing the `Retry-After` computation in `service.py`, the settings access in the router can be removed or consolidated.

---

### IN-02: `check_ip_rate_limit` and `check_username_rate_limit` are Structurally Identical — Code Duplication

**File:** `app/rate_limit/service.py:24-75`
**Issue:** `check_ip_rate_limit` and `check_username_rate_limit` are byte-for-byte identical except for the Redis key prefix (`rl:ip:{ip}` vs `rl:user:{email}`). Both compute `now_ms`, `cutoff_ms`, call `zremrangebyscore`, call `zcard`, and return `count >= settings.RATE_LIMIT_MAX_ATTEMPTS`. The two-function split is a deliberate design choice (documented as matching calling context), but the duplication means any future change to the check logic (e.g., adding `ZRANGE` for CR-02, or changing the threshold comparison) must be applied in two places.

**Fix:** Extract the shared logic into a private helper:

```python
def _check_key_rate_limit(key: str, r: redis.Redis) -> bool:
    now_ms: int = time.time_ns() // 1_000_000
    cutoff_ms: int = now_ms - (settings.RATE_LIMIT_WINDOW_SECONDS * 1_000)
    r.zremrangebyscore(key, "-inf", cutoff_ms)
    return r.zcard(key) >= settings.RATE_LIMIT_MAX_ATTEMPTS

def check_ip_rate_limit(ip: str, r: redis.Redis) -> bool:
    return _check_key_rate_limit(f"rl:ip:{ip}", r)

def check_username_rate_limit(email: str, r: redis.Redis) -> bool:
    return _check_key_rate_limit(f"rl:user:{email}", r)
```

---

_Reviewed: 2026-05-12_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
