---
phase: 03-rate-limiting-hardening
plan: 01
subsystem: rate-limit
tags: [rate-limiting, redis, sliding-window, fastapi, dependency-injection]
dependency_graph:
  requires: [02-05]
  provides: [app/rate_limit/service.py, app/rate_limit/dependencies.py]
  affects: [app/core/config.py, app/auth/router.py (wave 2)]
tech_stack:
  added: []
  patterns:
    - Redis sorted-set sliding-window rate limiting (ZREMRANGEBYSCORE + ZCARD)
    - FastAPI guard dependency with no return value (raises HTTPException)
    - nanosecond-precision ZADD member to prevent same-millisecond collision
key_files:
  created:
    - app/rate_limit/service.py
    - app/rate_limit/dependencies.py
  modified:
    - app/core/config.py
decisions:
  - D-11 deviation: nanosecond member in ZADD (str(time.time_ns())) vs D-11 spec (now_ms); prevents ZCARD undercount per RESEARCH Pitfall 2
  - D-08: IP-only check in dependency; per-username check deferred to router (wave 2)
  - D-09: sequential Redis commands accepted; no Lua script
metrics:
  duration: ~15 minutes
  completed: 2026-05-12
  tasks_completed: 3
  tasks_total: 3
  files_created: 2
  files_modified: 1
---

# Phase 3 Plan 01: Rate Limiting Foundation Summary

**One-liner:** Redis sorted-set sliding-window service and FastAPI IP-guard dependency, with nanosecond-precision ZADD members, wired to configurable Settings fields.

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Extend Settings with RATE_LIMIT_* fields | 7a515c3 | app/core/config.py |
| 2 | Create app/rate_limit/service.py | d9cb58e | app/rate_limit/service.py |
| 3 | Create app/rate_limit/dependencies.py | d6f0586 | app/rate_limit/dependencies.py |

## What Was Built

**app/core/config.py** — Extended Settings class with two new optional fields:
- `RATE_LIMIT_MAX_ATTEMPTS: int = 5` — max failed attempts before 429
- `RATE_LIMIT_WINDOW_SECONDS: int = 60` — sliding window duration in seconds
- Both overridable via environment variables per pydantic-settings behavior

**app/rate_limit/service.py** — Three service functions:
- `check_ip_rate_limit(ip, r) -> bool` — checks `rl:ip:{ip}` sorted set (ZREMRANGEBYSCORE → ZCARD)
- `check_username_rate_limit(email, r) -> bool` — checks `rl:user:{email}` sorted set (same pattern)
- `record_failure(ip, email, r) -> None` — writes failure to both sorted sets (ZADD + EXPIRE)

**app/rate_limit/dependencies.py** — FastAPI guard dependency:
- `require_not_rate_limited(request, r) -> None`
- Delegates IP check to `rate_svc.check_ip_rate_limit()`
- Raises `HTTPException(429)` with `Retry-After` header when IP is over threshold
- Ready for injection as `_: None = Depends(require_not_rate_limited)` in wave 2

## Decisions Made

| Decision | Rationale |
|----------|-----------|
| Split `check_rate_limit` into `check_ip_rate_limit` + `check_username_rate_limit` | Resolves dead-import issue from checker: dependency cannot access `body.email`; two focused functions match the two calling contexts cleanly |
| D-11 deviation: `str(time.time_ns())` as ZADD member | RESEARCH Pitfall 2: same-millisecond failures update existing member score instead of adding new entry, causing ZCARD to undercount by 1. Nanosecond member eliminates this. D-09 accepted race is unchanged. |
| IP-only check in `require_not_rate_limited` | Per-username check requires `body.email` which is unavailable in plain `Depends()` — deferred to wave 2 router inline check |
| `request.client.host if request.client else "unknown"` guard | Assumption A3: protects against None client in test environments; falls back to shared `rl:ip:unknown` key |

## Deviations from Plan

### Auto-fixed Issues

None — plan executed exactly as written. The D-11 deviation (nanosecond member vs millisecond member) was already specified in the plan's action section and documented in the task's module docstring.

### Notes on Service Function Split

The plan's `must_haves` and action sections already specified the service split (two focused `check_*` functions instead of one combined function) — this was a design decision made during planning, not an execution deviation.

## Requirements Satisfied

| Requirement | Description | How Satisfied |
|-------------|-------------|---------------|
| RATE-01 | Failed login attempts tracked per IP in Redis sorted set | `check_ip_rate_limit` + `record_failure` write to `rl:ip:{ip}` |
| RATE-02 | Failed login attempts tracked per username in Redis sorted set | `check_username_rate_limit` + `record_failure` write to `rl:user:{email}` |
| RATE-03 | Requests exceeding threshold return 429 with Retry-After header | `require_not_rate_limited` raises `HTTPException(429, headers={"Retry-After": ...})` |
| RATE-04 | Thresholds configurable via env vars | `RATE_LIMIT_MAX_ATTEMPTS` and `RATE_LIMIT_WINDOW_SECONDS` in Settings |
| RATE-05 | IP extracted safely | `request.client.host if request.client else "unknown"` |

## Verification Results

All four verification commands passed:

```
Settings PASS    — RATE_LIMIT_MAX_ATTEMPTS=5, RATE_LIMIT_WINDOW_SECONDS=60
Service PASS     — check_ip_rate_limit, check_username_rate_limit, record_failure importable
Dependency PASS  — require_not_rate_limited importable
Package import PASS — app.rate_limit package intact, __init__.py unchanged
```

## Known Stubs

None — all functions are fully implemented. Wave 2 will wire the dependency and inline check into `app/auth/router.py`, which is out of scope for this plan.

## Threat Surface Scan

No new network endpoints introduced in this plan. New files add Redis write operations (ZADD, EXPIRE) but these are server-side counters only — no new trust boundaries created.

Threat model coverage from plan:

| Threat | Disposition | Implementation |
|--------|-------------|----------------|
| T-03-01: email case-variation bypass | mitigate | `email` parameter docs require pre-lowercased input; enforced in wave 2 router |
| T-03-02: 429 timing oracle | accept | Documented in module docstring and RESEARCH Pitfall 5 |
| T-03-03: rl:ip:unknown DoS | accept | Shared key falls back to rate-limiting all null-client requests |
| T-03-04: same-ms ZADD collision | accept/mitigate | Mitigated by nanosecond member (D-11 deviation) |

## Self-Check: PASSED

Files created/modified:
- FOUND: app/core/config.py (modified with RATE_LIMIT_* fields)
- FOUND: app/rate_limit/service.py (created)
- FOUND: app/rate_limit/dependencies.py (created)

Commits verified:
- 7a515c3: feat(03-01): add RATE_LIMIT_MAX_ATTEMPTS and RATE_LIMIT_WINDOW_SECONDS to Settings
- d9cb58e: feat(03-01): create rate limiting service with sliding-window check functions
- d6f0586: feat(03-01): create require_not_rate_limited FastAPI guard dependency
