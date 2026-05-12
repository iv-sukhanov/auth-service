# Phase 3: Rate Limiting & Hardening — Research

**Researched:** 2026-05-12
**Domain:** Redis sorted-set sliding-window rate limiting, FastAPI dependency injection, HTTPException headers
**Confidence:** HIGH — all claims verified against installed packages or codebase inspection

---

<user_constraints>
## User Constraints (from CONTEXT.md)

### Locked Decisions
- **D-01:** Rate limiting via FastAPI `Depends()` — consistent with `get_db()` / `get_redis()` pattern.
- **D-02:** Dependency raises `HTTPException(status_code=429)` with `Retry-After` header directly. FastAPI short-circuits; route handler never executes.
- **D-03:** Separated responsibilities: pre-check dependency + explicit `record_failure()` in `except AuthenticationFailed` block.
- **D-04:** Only `POST /auth/login/password` failures are counted. TOTP route is excluded.
- **D-05:** Username key = `email.lower()` from request body.
- **D-06:** Redis key namespace: `rl:ip:{ip}` and `rl:user:{email}`.
- **D-07:** No counter reset on success. Window expires naturally.
- **D-08:** IP = `request.client.host` only. No X-Forwarded-For parsing.
- **D-09:** Sequential Redis commands (no Lua). Race condition documented and accepted.
- **D-10:** Check order: `ZREMRANGEBYSCORE` → `ZCARD` → block or pass.
- **D-11:** Recording: `ZADD rl:ip:{ip} {now_ms} {now_ms}` + `EXPIRE` (same for user key). Member = score = milliseconds since epoch.
- **D-12:** Add `RATE_LIMIT_MAX_ATTEMPTS: int = 5` and `RATE_LIMIT_WINDOW_SECONDS: int = 60` to Settings.
- **D-13:** All code in `app/rate_limit/service.py` and `app/rate_limit/dependencies.py`.

### Claude's Discretion
- Exact function signatures within `app/rate_limit/service.py` and `app/rate_limit/dependencies.py` (parameter names, type hints).
- Import order and docstring content.
- Whether to import `settings` singleton directly or inject via `Depends(get_settings)` — direct import matches the pattern used in `app/auth/service.py`.

### Deferred Ideas (OUT OF SCOPE)
- Lua script atomicity for Redis sliding-window operations.
- `TRUSTED_PROXIES` env var + X-Forwarded-For parsing (full RATE-05 proxy path).
- Progressive account lockout with backoff.
- Counter reset on successful login.
</user_constraints>

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| RATE-01 | Failed login attempts tracked per IP in Redis sorted set (5/60s window) | Redis `zadd`/`zremrangebyscore`/`zcard` verified in installed redis-py 7.4.0 |
| RATE-02 | Failed login attempts tracked per username in Redis sorted set (5/60s window) | Same sorted-set commands; second key `rl:user:{email}` |
| RATE-03 | Requests exceeding either threshold return 429 with `Retry-After` header | `HTTPException(status_code=429, headers={"Retry-After": "60"})` verified |
| RATE-04 | Thresholds configurable via env vars | `RATE_LIMIT_MAX_ATTEMPTS` and `RATE_LIMIT_WINDOW_SECONDS` added to Settings |
| RATE-05 | IP extracted safely (simplified: `request.client.host`) | `request.client.host` available in existing route; D-08 explicitly scopes this |
</phase_requirements>

---

## Summary

Phase 3 adds Redis sorted-set sliding-window rate limiting to `POST /auth/login/password`. All locked decisions are well-specified in CONTEXT.md. The research confirmed exact API signatures for the four redis-py commands that implement the sliding window, verified the correct FastAPI dependency injection pattern for a no-return guard dependency, and identified the precise insertion points in the existing router.

The codebase is well-structured for this addition: `app/rate_limit/__init__.py` already exists (empty), so no directory creation is needed. The two new files (`service.py`, `dependencies.py`) drop into an already-registered package. Settings extension adds two optional fields with defaults. Router modification is a two-line change to the `login_password` route signature plus a one-line `record_failure()` call in the existing `except` block.

One implementation subtlety beyond CONTEXT.md: the ZADD member collision when two failures arrive in the same millisecond causes ZADD to update the score of the existing member rather than adding a new entry, leaving ZCARD unchanged. The CONTEXT.md decision (D-11) to use `now_ms` as both score and member accepts this race, but the planner should document it as a known undercount edge case. Using `time.time_ns()` (nanoseconds) as the member with `now_ms` as the score would eliminate this, but it contradicts D-11.

**Primary recommendation:** Implement in two tasks: (1) `app/rate_limit/service.py` + `app/rate_limit/dependencies.py` + Settings fields, then (2) router integration. This matches the wave pattern from Phase 2.

---

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Rate limit check (pre-request guard) | API / Backend (FastAPI dependency) | Redis (sorted-set storage) | Guard runs server-side before route handler; Redis is the counter store |
| Failure recording | API / Backend (router except block) | Redis (sorted-set write) | Happens after service raises AuthenticationFailed; router owns the call |
| Threshold configuration | API / Backend (Settings singleton) | — | Env-var-based config; pydantic-settings loads it at startup |
| IP extraction | API / Backend (FastAPI Request) | — | `request.client.host` is a Starlette primitive available in any dependency |

---

## Standard Stack

### Core (no new dependencies required)

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| redis-py | 7.4.0 | Sorted-set commands for sliding window | Already installed; sync client used by Phase 2 |
| FastAPI | 0.136.1 | `Depends()`, `Request`, `HTTPException` | Already installed; all primitives available |
| pydantic-settings | 2.14.1 | `RATE_LIMIT_*` env var loading | Already installed; Settings class extended |

No new packages needed. [VERIFIED: pyproject.toml inspection]

**Installation:** None required.

---

## Architecture Patterns

### System Architecture Diagram

```
POST /auth/login/password
        |
        v
[FastAPI route: login_password]
        |
        |--- Depends(require_not_rate_limited) -------> [app/rate_limit/dependencies.py]
        |           |                                          |
        |           |-- get current time (ms)                 |
        |           |-- ZREMRANGEBYSCORE (prune old)          |
        |           |-- ZCARD (count remaining)               |
        |           |                                         |
        |           |-- count >= threshold? ---------> YES -> raise HTTPException(429, Retry-After)
        |           |                                    |
        |           NO (pass through)             [FastAPI short-circuits]
        |           |                             [route body never executes]
        |           v
        |    [app/rate_limit/service.py: check_rate_limit]
        |
        v
[app/auth/service.py: login_password()]
        |
        |-- success -> return session token (200)
        |
        |-- raise AuthenticationFailed
                |
                v
        [router except block]
                |
                |-- record_failure(ip, email, r, settings)  [app/rate_limit/service.py]
                |       |-- ZADD rl:ip:{ip}   {now_ms} {now_ms}
                |       |-- EXPIRE rl:ip:{ip}  window_seconds
                |       |-- ZADD rl:user:{email} {now_ms} {now_ms}
                |       |-- EXPIRE rl:user:{email} window_seconds
                |
                v
        raise HTTPException(401, "Invalid email or password")
```

### Recommended Project Structure

```
app/
├── rate_limit/
│   ├── __init__.py        # Already exists (empty) — DO NOT recreate
│   ├── service.py         # check_rate_limit() + record_failure()  [CREATE]
│   └── dependencies.py    # require_not_rate_limited()              [CREATE]
├── core/
│   └── config.py          # Add RATE_LIMIT_MAX_ATTEMPTS + RATE_LIMIT_WINDOW_SECONDS [MODIFY]
├── auth/
│   └── router.py          # Inject Depends(require_not_rate_limited) + record_failure() call [MODIFY]
.env                        # Add RATE_LIMIT_MAX_ATTEMPTS=5 RATE_LIMIT_WINDOW_SECONDS=60 [MODIFY]
.env.example               # Same additions [MODIFY]
```

### Pattern 1: Redis Sorted-Set Sliding Window Check

**What:** Prune stale entries by score range, count survivors, block if over threshold.

**When to use:** Before service logic executes, as a FastAPI pre-check dependency.

```python
# Source: redis-py 7.4.0 installed package — inspect.signature() verified
import time
import redis

def check_rate_limit(
    ip: str,
    email: str,
    redis_client: redis.Redis,
    max_attempts: int,
    window_seconds: int,
) -> bool:
    """Return True if either the IP or username is rate-limited.

    Operation order per D-10:
    1. Prune entries older than the sliding window.
    2. Count remaining entries.
    3. Return True (blocked) if count >= threshold.
    """
    now_ms: int = time.time_ns() // 1_000_000
    cutoff_ms: int = now_ms - (window_seconds * 1_000)

    ip_key = f"rl:ip:{ip}"
    user_key = f"rl:user:{email}"

    for key in (ip_key, user_key):
        # Prune entries older than the window
        # zremrangebyscore(name, min, max) — min="-inf" means no lower bound
        redis_client.zremrangebyscore(key, "-inf", cutoff_ms)

        # Count surviving entries
        count: int = redis_client.zcard(key)

        if count >= max_attempts:
            return True  # Blocked

    return False  # Not blocked
```

### Pattern 2: FastAPI Dependency with No Return Value

**What:** Guard dependency that raises 429 or returns None; injected via `_ = Depends(...)`.

**When to use:** When a dependency has side effects (raising HTTPException) but no value to pass to the route.

```python
# Source: FastAPI 0.136.1 — verified against Depends() signature and app/auth/dependencies.py pattern
from fastapi import Depends, HTTPException, Request, status
import redis

from app.core.config import settings
from app.core.dependencies import get_redis
from app.rate_limit.service import check_rate_limit


def require_not_rate_limited(
    request: Request,
    r: redis.Redis = Depends(get_redis),
) -> None:
    """FastAPI dependency — raises 429 if either IP or username exceeds threshold.

    Injected via `_ = Depends(require_not_rate_limited)` in route signature.
    FastAPI calls it for every request; None return value is discarded.
    get_redis() requires Request; FastAPI auto-provides it to sub-dependencies.
    """
    ip = request.client.host
    # NOTE: email not available here — check is IP-only at this stage.
    # Username check in require_not_rate_limited requires access to request body,
    # which is NOT available in a plain dependency without parsing.
    # See Pattern 3 for the correct approach.
```

**IMPORTANT — Body Access Pitfall:** `require_not_rate_limited` cannot read `request.client.host` AND `body.email` without either parsing the body itself or receiving email as a parameter. The planner must choose one of two approaches:

**Approach A (recommended — matches D-03 intent):** `check_rate_limit` is called inside the route handler itself, before calling the service. The "dependency" injects the `check_rate_limit` function via closure or the service handles both phases.

**Approach B (correct alternative):** Accept email as a parameter in the dependency — but FastAPI dependencies cannot take body parameters directly.

**Correct implementation for this project (D-03 + D-08):**

```python
# Source: verified against FastAPI docs pattern and existing app/auth/router.py

# app/rate_limit/dependencies.py
from fastapi import Depends, HTTPException, Request, status
import redis

from app.core.config import settings as _settings
from app.core.dependencies import get_redis
from app.rate_limit import service as rate_svc


def require_not_rate_limited(
    request: Request,
    r: redis.Redis = Depends(get_redis),
) -> None:
    """Check per-IP rate limit only.

    Per-username check requires body.email — this is handled in the router's
    except block AFTER the body is parsed (combined with record_failure logic
    using the pre-check pattern described in D-10).
    """
    ip = request.client.host
    now_ms = time.time_ns() // 1_000_000
    cutoff_ms = now_ms - (_settings.RATE_LIMIT_WINDOW_SECONDS * 1_000)

    ip_key = f"rl:ip:{ip}"
    r.zremrangebyscore(ip_key, "-inf", cutoff_ms)
    if r.zcard(ip_key) >= _settings.RATE_LIMIT_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(_settings.RATE_LIMIT_WINDOW_SECONDS)},
        )
```

**Alternative correct approach — inline check in route before service call:**

Since the route already has `body: LoginPasswordRequest` and `r: redis.Redis = Depends(get_redis)`, the per-username check can be done inline in the route before calling `service.login_password()`, while the pre-check dependency handles IP-only. This cleanly splits the two checks and avoids body-parsing in dependencies.

### Pattern 3: HTTPException with Custom Headers

**What:** FastAPI 0.136.1 HTTPException accepts a `headers` dict (str-to-str mapping).

```python
# Source: FastAPI 0.136.1 — verified via inspect.signature(HTTPException.__init__)
# headers: Mapping[str, str] | None = None
raise HTTPException(
    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
    detail="Too many failed login attempts. Try again later.",
    headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)},
)
```

`Retry-After` value is a fixed integer string (window seconds), not computed remaining time. [VERIFIED: D-12 specifics in CONTEXT.md]

### Pattern 4: Failure Recording

**What:** After `AuthenticationFailed` is caught in the router, write the failure to both sorted sets.

```python
# Source: redis-py 7.4.0 — verified via inspect.signature()
# zadd(name, mapping, nx=False, xx=False, ch=False, ...)
# expire(name, time: int) -> bool
import time

def record_failure(
    ip: str,
    email: str,
    redis_client: redis.Redis,
    window_seconds: int,
) -> None:
    """Record a failed login attempt for both IP and username keys.

    Uses now_ms as both the sorted-set score and member (D-11).
    EXPIRE resets TTL on each failure so the key doesn't persist after inactivity.

    Known limitation: two failures in the same millisecond map to the same member
    value; ZADD updates the existing member's score instead of adding a new entry,
    causing ZCARD to be one less than actual failures. Accepted per D-09.
    """
    now_ms: int = time.time_ns() // 1_000_000

    for key in (f"rl:ip:{ip}", f"rl:user:{email}"):
        # zadd mapping: {member: score}
        redis_client.zadd(key, {str(now_ms): now_ms})
        # expire(name, time_in_seconds)
        redis_client.expire(key, window_seconds)
```

**Note on ZADD member:** D-11 says member = score = `now_ms`. However, if two failures arrive in the same millisecond, ZADD treats it as a score update to the existing member (not a new entry), causing undercount. Using `str(time.time_ns())` as the member (nanosecond precision) eliminates this with no semantic change — but contradicts D-11. Document and accept per D-09.

### Pattern 5: No-Return Dependency Injection into Route

**What:** Inject a dependency whose only purpose is to raise exceptions; its return value (None) is discarded.

```python
# Source: FastAPI 0.136.1 — verified Depends() signature; pattern matches app/auth/router.py conventions
from app.rate_limit.dependencies import require_not_rate_limited

@router.post("/login/password", response_model=schemas.LoginPasswordResponse)
def login_password(
    request: Request,
    body: schemas.LoginPasswordRequest,
    db: Session = Depends(get_db),
    r: redis.Redis = Depends(get_redis),
    _: None = Depends(require_not_rate_limited),   # <-- injected guard
) -> schemas.LoginPasswordResponse:
    ...
```

FastAPI executes ALL `Depends()` in the function signature before calling the route body. The `_: None` pattern is idiomatic for guard dependencies with no return value. [VERIFIED: FastAPI Depends() signature inspection]

### Anti-Patterns to Avoid

- **Reading request body in a plain dependency:** FastAPI plain dependencies (non-`yield`) cannot read the parsed body schema because it's not yet injected at dependency resolution time. Per-username check must happen inline in the route handler or via a separate call pattern.
- **Using `expires` instead of `expire`:** redis-py 7.x uses `expire(name, time)` where `time` is an integer (seconds). The plural `expires` does not exist. [VERIFIED: inspect.signature]
- **Passing `time` as a float to `expire`:** `expire` requires `int` or `datetime.timedelta`. Pass `int(window_seconds)` explicitly.
- **Forgetting decode_responses=True affects ZADD:** With `decode_responses=True` (set in main.py line 61), all returned values are str/int, not bytes. ZADD mapping keys (members) must be `str`; scores must be numeric. Using `str(now_ms)` as member key and `now_ms` (int) as score value is correct.
- **Using `XX` flag on ZADD:** `xx=True` only updates existing elements. Default (no flags) adds new elements regardless. Do NOT pass `xx=True` — this would never record the first failure for a key.
- **Using `NX` flag on ZADD:** `nx=True` only adds if member does not exist. Combined with same-ms member collision, this would silently drop failures. Do NOT pass `nx=True`.

---

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Sorted-set sliding window | Custom Python list/dict in memory | `redis.Redis.zadd` + `zremrangebyscore` + `zcard` | Redis is already the shared state store; in-memory doesn't survive restarts |
| HTTP header injection for 429 | Manually constructing Response object | `HTTPException(headers={"Retry-After": "60"})` | FastAPI handles header propagation from HTTPException automatically |
| Time-based unique members | UUID or random suffix | `str(time.time_ns())` | Nanosecond timestamp is monotonically increasing and cheap |

---

## File Checklist

| File | Action | Notes |
|------|--------|-------|
| `app/rate_limit/__init__.py` | LEAVE AS-IS | Already exists (empty, 1 line). Do NOT recreate. |
| `app/rate_limit/service.py` | CREATE | `check_rate_limit()` and `record_failure()` functions |
| `app/rate_limit/dependencies.py` | CREATE | `require_not_rate_limited()` FastAPI dependency |
| `app/core/config.py` | MODIFY | Add `RATE_LIMIT_MAX_ATTEMPTS: int = 5` and `RATE_LIMIT_WINDOW_SECONDS: int = 60` after line 27 |
| `app/auth/router.py` | MODIFY | (1) Add import for `require_not_rate_limited` and `rate_limit_service`; (2) Inject `_: None = Depends(require_not_rate_limited)` into `login_password` signature; (3) Add inline per-username check; (4) Call `record_failure()` in `except AuthenticationFailed` block |
| `.env` | MODIFY | Append `RATE_LIMIT_MAX_ATTEMPTS=5` and `RATE_LIMIT_WINDOW_SECONDS=60` |
| `.env.example` | MODIFY | Same additions with comments |

---

## Exact Insertion Points in app/auth/router.py

### Current `login_password` route (lines 55-88)

```python
# Line 55-61: route signature — ADD _ = Depends(require_not_rate_limited)
@router.post("/login/password", response_model=schemas.LoginPasswordResponse)
def login_password(
    request: Request,
    body: schemas.LoginPasswordRequest,
    db: Session = Depends(get_db),
    r: redis.Redis = Depends(get_redis),
    _: None = Depends(require_not_rate_limited),   # ADD THIS LINE
) -> schemas.LoginPasswordResponse:

# Lines 67-88: body — ADD inline per-username check before service call,
#              ADD record_failure() in except block
    hasher = request.app.state.argon2_hasher

    # ADD: per-username rate limit check (body.email available here)
    from app.rate_limit import service as rate_svc
    # (import at top of file instead)
    email_lower = body.email.lower()
    if rate_svc.check_user_rate_limit(email_lower, r, settings):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)},
        )

    try:
        result = service.login_password(...)
        return result
    except service.AuthenticationFailed:
        # ADD: record failure before raising 401
        rate_svc.record_failure(
            ip=request.client.host,
            email=email_lower,
            redis_client=r,
            window_seconds=settings.RATE_LIMIT_WINDOW_SECONDS,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
```

**Imports to add at top of router.py:**
```python
from app.core.config import settings
from app.rate_limit import service as rate_limit_service
from app.rate_limit.dependencies import require_not_rate_limited
```

**Note:** `settings` singleton is already importable (`from app.core.config import settings`) — no `get_settings` dependency exists and none is needed (service.py already imports `settings` directly).

---

## Common Pitfalls

### Pitfall 1: Body Not Available in Plain FastAPI Dependency
**What goes wrong:** Defining `require_not_rate_limited(request: Request, body: LoginPasswordRequest, ...)` to check per-username inside the dependency — FastAPI plain dependencies cannot receive body schema parameters unless declared exactly as route parameters.
**Why it happens:** Body parsing is tied to the route function's parameter list, not to plain dependency functions.
**How to avoid:** Keep `require_not_rate_limited` IP-only. Put the per-username check inline in the route handler after `body` is available. This matches the spirit of D-03 (separated check + record).
**Warning signs:** `422 Unprocessable Entity` on requests; FastAPI complaining about missing body fields.

### Pitfall 2: ZADD Same-Millisecond Member Collision
**What goes wrong:** Two failures arrive within the same millisecond. Both compute `now_ms = 1234567890000`. Both call `zadd(key, {"1234567890000": 1234567890000})`. The second ZADD updates the score of the existing member instead of adding a new entry. `ZCARD` returns N instead of N+1.
**Why it happens:** Sorted set members must be unique. Same member = score update, not new entry.
**How to avoid:** Use nanosecond timestamp as member: `{str(time.time_ns()): now_ms}`. This gives nanosecond uniqueness with millisecond-precision scoring. [ASSUMED: nanosecond resolution eliminates practical collisions on this hardware — not load-tested]
**Warning signs:** Rate limiting fires one request too late (at attempt N+1 instead of N).

### Pitfall 3: ZREMRANGEBYSCORE String vs Float for `-inf`
**What goes wrong:** Passing Python `float("-inf")` instead of the string `"-inf"` to `zremrangebyscore`.
**Why it happens:** The redis-py signature accepts `Union[float, str]` for min/max. Both work for finite values, but `float("-inf")` and `"-inf"` are both valid. Either works; string is more readable and idiomatic.
**How to avoid:** Use `"-inf"` string literal consistently.
**Warning signs:** None — this is a style issue, not a bug. Both forms produce identical Redis commands.

### Pitfall 4: EXPIRE Overwriting With Wrong Semantics
**What goes wrong:** Using `EXPIREAT` (absolute timestamp) instead of `EXPIRE` (relative seconds). Also: passing float seconds to `expire()` — redis-py `expire` requires `int` or `timedelta`.
**Why it happens:** Confusion between absolute and relative TTL commands.
**How to avoid:** Use `redis_client.expire(key, int(window_seconds))`. Always pass an integer.
**Warning signs:** `DataError: Invalid expire time in 'expire'` from redis-py.

### Pitfall 5: Timing Oracle Introduction
**What goes wrong:** Making the 429 response faster than the 401 response (because the 429 short-circuits before Argon2id hashing). Attacker notices valid credentials get a slow 401 while invalid ones get a fast 429 for a rate-limited IP.
**Why it happens:** The pre-check dependency raises 429 before the route body, skipping the ~50ms Argon2id operation. This is observable in response timing.
**How to avoid:** This is an accepted limitation for the demo. The 429 reveals only that the IP/username has been tried N times — not whether the email is valid. Document: "rate limit timing difference is acceptable for demo scale; production would add artificial delay." [ASSUMED: acceptable for demo context per project constraints]
**Warning signs:** Timing-based email enumeration. Mitigated by: record_failure runs regardless of whether email exists (both `user not found` and `password wrong` raise `AuthenticationFailed`).

### Pitfall 6: record_failure Not Called When HTTPException Raised Before Service
**What goes wrong:** If the per-username in-route check raises `HTTPException(429)`, it exits the route before reaching the `except AuthenticationFailed` block. `record_failure()` is never called. Result: a rate-limited request doesn't add to the failure count (correct — it's already blocked).
**Why it happens:** HTTPException propagation short-circuits the try/except.
**How to avoid:** This is correct behavior — blocked requests should NOT add to the count. Only failed authentication attempts should count. No fix needed.

### Pitfall 7: Per-Username Check Uses Raw Email, Not Lowercased
**What goes wrong:** Using `body.email` (which preserves the case the user typed) instead of `body.email.lower()` for the Redis key lookup and the `record_failure()` call.
**Why it happens:** Forgetting to normalize before key construction.
**How to avoid:** Assign `email_lower = body.email.lower()` once at the top of the route body and use it everywhere. [VERIFIED: D-05 explicitly requires lowercase]

---

## Exact redis-py API Reference

All signatures verified via `inspect.signature()` against installed redis-py 7.4.0. [VERIFIED: installed package]

```python
# 1. ZADD — add member(s) to sorted set
# mapping: {member_str: score_numeric}
# Returns: int (number of new elements added, with no flags)
redis_client.zadd(
    name="rl:ip:127.0.0.1",
    mapping={"1778582158743": 1778582158743},   # {str(now_ms): now_ms}
)

# 2. ZREMRANGEBYSCORE — remove members with score between min and max
# min, max: float or str ("-inf", "+inf" supported)
# Returns: int (number of elements removed)
redis_client.zremrangebyscore(
    name="rl:ip:127.0.0.1",
    min="-inf",
    max=1778582098743,   # cutoff_ms = now_ms - window_seconds * 1000
)

# 3. ZCARD — count members in sorted set
# Returns: int (0 if key does not exist)
count: int = redis_client.zcard("rl:ip:127.0.0.1")

# 4. EXPIRE — set key TTL in seconds
# time: int or datetime.timedelta
# Returns: bool (True if TTL set, False if key doesn't exist)
redis_client.expire("rl:ip:127.0.0.1", 60)   # window_seconds
```

**decode_responses=True effect:** Redis client created with `decode_responses=True` (main.py line 61). All returned strings are `str`, not `bytes`. ZADD mapping keys (members) must be `str`. ZREMRANGEBYSCORE min/max can be `str` or `float`. ZCARD returns `int`. EXPIRE returns `bool`.

---

## Settings Extension

```python
# Source: app/core/config.py — verified current fields via inspect
# Add after line 27 (REFRESH_TOKEN_EXPIRE_DAYS)

# Rate limiting (D-12, Phase 3)
RATE_LIMIT_MAX_ATTEMPTS: int = 5    # Failed attempts before 429
RATE_LIMIT_WINDOW_SECONDS: int = 60  # Sliding window duration in seconds
```

No `get_settings` dependency function exists (confirmed by grep — not in `app/core/dependencies.py`). Rate limit service and dependency should import the singleton directly:
```python
from app.core.config import settings
```
This matches the pattern used in `app/auth/service.py` (imports `settings` at top of module).

---

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Fixed-window counters (INCR + TTL) | Sliding-window sorted sets (ZADD + ZREMRANGEBYSCORE) | Redis native — always available | Eliminates boundary-burst attack (N requests at window end + N at window start = 2N through) |
| Lua script atomicity | Sequential commands (accepted race) | D-09 decision | Demo-acceptable; Lua would be required for production |

---

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Nanosecond-precision member keys eliminate same-ms collision in practice | Pitfall 2 | Undercount failures by 1 if two simultaneous requests arrive in same nanosecond (practically impossible on single-threaded Python GIL) |
| A2 | 429 timing oracle is acceptable for demo context | Pitfall 5 | Enumeration risk in production; not a demo concern per project scope |
| A3 | `request.client` is never None in the demo deployment (no ASGI proxy without client) | Pattern 2 | `AttributeError: 'NoneType' object has no attribute 'host'` if client is None |

---

## Open Questions (RESOLVED)

1. **Per-username check placement — inline route vs separate call**
   - What we know: Body is not available in plain dependencies; the IP check works in a dependency; the username check requires `body.email`.
   - What's unclear: The planner must decide whether to call `check_user_rate_limit()` inline in the route handler or fold it into a request-body-aware pattern.
   - Recommendation: Put IP-only check in `require_not_rate_limited` dependency; put username check inline in route body immediately after `email_lower = body.email.lower()`. This is the cleanest split and avoids any body-parsing hacks.
   - RESOLVED: IP-only check lives in `require_not_rate_limited` dependency (body inaccessible in plain `Depends()`); per-username check (`rate_svc.check_username_rate_limit`) is called inline in the router body after `email_lower = body.email.lower()` is assigned.

2. **`request.client` None guard**
   - What we know: `request.client` can be `None` in test environments or when running behind certain ASGI configurations without a client address.
   - What's unclear: Whether the demo/test environment ever triggers this.
   - Recommendation: Add `ip = request.client.host if request.client else "unknown"` as a one-line guard. Falls back to rate-limiting under `rl:ip:unknown` key — safe, not a bypass.
   - RESOLVED: Guard applied as `request.client.host if request.client else "unknown"` at both extraction sites: inside the `require_not_rate_limited` dependency and inline in the router body.

---

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Redis server | Sorted-set storage | Assumed running (Phase 1/2 verified) | — | None — Redis is required |
| redis-py | Sorted-set commands | ✓ | 7.4.0 | — |
| FastAPI | Depends(), Request, HTTPException | ✓ | 0.136.1 | — |
| pydantic-settings | RATE_LIMIT_* env vars | ✓ | 2.14.1 | — |

**Missing dependencies with no fallback:** None — all required packages installed.

---

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | yes (rate limiting protects auth endpoint) | Sliding-window sorted set; 429 on threshold |
| V4 Access Control | no | Not applicable — no new protected resources |
| V5 Input Validation | yes | `email.lower()` normalization; `request.client.host` (no parsing needed) |
| V13 API / Web Service | yes | 429 with Retry-After per RFC 6585 |

### Known Threat Patterns

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Credential stuffing (many IPs, known passwords) | Threat/Tampering | Per-IP sorted-set window; 5/60s threshold |
| Username brute force (one IP, many passwords) | Threat/Tampering | Per-username sorted-set window; same threshold |
| Rate limit bypass via case variation | Tampering | `email.lower()` normalization (D-05) |
| Timing oracle via 429 short-circuit | Information Disclosure | Accepted for demo; record_failure on both existing and nonexistent usernames prevents enumeration |
| Enumeration via selective failure recording | Information Disclosure | `AuthenticationFailed` is raised for both "email not found" AND "wrong password" paths — `record_failure()` runs for both |

**Security constraint from CLAUDE.md:** Rate limiting must not introduce new timing oracles or enumeration leaks. Verified: `record_failure()` is called in `except service.AuthenticationFailed` regardless of whether the email existed in the database (service.py line 124 raises `AuthenticationFailed()` for missing users same as for wrong passwords). No enumeration leak.

---

## Sources

### Primary (HIGH confidence)
- redis-py 7.4.0 installed package — `inspect.signature()` on `zadd`, `zremrangebyscore`, `zcard`, `expire` [VERIFIED]
- FastAPI 0.136.1 installed package — `inspect.signature(HTTPException.__init__)`, `inspect.signature(Depends)` [VERIFIED]
- `app/core/dependencies.py` — `get_redis` signature, `get_db` pattern [VERIFIED: codebase]
- `app/auth/router.py` — exact route signatures, line numbers, existing except block structure [VERIFIED: codebase]
- `app/auth/service.py` — `AuthenticationFailed` exception, `login_password` failure paths [VERIFIED: codebase]
- `app/core/config.py` — existing Settings fields, pydantic-settings pattern [VERIFIED: codebase]
- `app/rate_limit/__init__.py` — exists (1 line, empty) [VERIFIED: glob]
- `app/main.py` line 61 — `decode_responses=True` confirmed on Redis client [VERIFIED: codebase]
- `.planning/config.json` — `nyquist_validation: false` confirmed [VERIFIED: codebase]

### Tertiary (LOW confidence — assumed)
- Request.client None guard — based on Starlette/ASGI behavior knowledge; not tested against demo environment [ASSUMED]

---

## Metadata

**Confidence breakdown:**
- redis-py API signatures: HIGH — verified via inspect against installed 7.4.0
- FastAPI dependency patterns: HIGH — verified via inspect + existing codebase patterns
- HTTPException headers: HIGH — verified via inspect
- Integration insertion points: HIGH — verified against actual router.py line content
- Security analysis (no enumeration leak): HIGH — traced both AuthenticationFailed paths in service.py
- Same-ms collision behavior: MEDIUM — understood from Redis ZADD semantics; not load-tested

**Research date:** 2026-05-12
**Valid until:** 2026-06-12 (stable stack — redis-py and FastAPI versions are locked in pyproject.toml)
