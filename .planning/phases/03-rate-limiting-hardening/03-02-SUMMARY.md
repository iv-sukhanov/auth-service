---
phase: 03-rate-limiting-hardening
plan: 02
subsystem: rate-limit
tags: [rate-limiting, router-integration, fastapi, redis, verification]
dependency_graph:
  requires: [03-01]
  provides: [app/auth/router.py (rate-limited login_password)]
  affects: [.env, .env.example]
tech_stack:
  added: []
  patterns:
    - FastAPI guard dependency injection (_: None = Depends(...))
    - Inline per-username rate limit check in route handler body
    - Email normalization before rate limit keying and auth service call
key_files:
  created: []
  modified:
    - app/auth/router.py
    - .env
    - .env.example
decisions:
  - Split IP check (dependency) vs username check (inline) — body.email unavailable in plain Depends()
  - email_lower = body.email.lower() assigned once at route entry — prevents case-variation key bypass (D-05)
  - except HTTPException: raise preserved — prevents inline 429 from being caught by except Exception and re-raised as 500 (T-03-07)
metrics:
  duration: ~20 minutes
  completed: 2026-05-12
  tasks_completed: 3
  tasks_total: 3
  files_created: 0
  files_modified: 3
---

# Phase 3 Plan 02: Router Integration Summary

**One-liner:** Rate limiting wired into `login_password` — IP guard via dependency injection, per-username check inline, failure recording on auth failure, env vars confirmed and verified end-to-end.

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Modify login_password route and add imports | 09b345b | app/auth/router.py |
| 2 | Update .env and .env.example with RATE_LIMIT_* variables | be59f03 | .env, .env.example |
| 3 | checkpoint:human-verify — end-to-end rate limiting test | (human) | — |

## What Was Built

**app/auth/router.py** — `login_password` route updated with three integration points:
- `_: None = Depends(require_not_rate_limited)` in the route signature — IP sliding-window pre-check fires before the request body is parsed
- `email_lower = body.email.lower()` + `ip = request.client.host` assigned at route entry — normalized keys used throughout
- Inline `rate_limit_service.check_username_rate_limit(email=email_lower, r=r)` before the try block — per-username sliding-window check after body is available
- `rate_limit_service.record_failure(ip=ip, email=email_lower, r=r)` in `except service.AuthenticationFailed` — records failure to both `rl:ip:{ip}` and `rl:user:{email}` sorted sets before raising 401
- `except HTTPException: raise` clause preserved — ensures inline 429 bypasses the generic `except Exception` handler

**.env / .env.example** — Rate limiting section appended:
```
RATE_LIMIT_MAX_ATTEMPTS=5
RATE_LIMIT_WINDOW_SECONDS=60
```

## Decisions Made

| Decision | Rationale |
|----------|-----------|
| IP check in `require_not_rate_limited` dependency, username check inline | FastAPI body not available in plain `Depends()` — D-03 design, enforced by RESEARCH Pitfall 1 |
| `except HTTPException: raise` retained | T-03-07: without it, `HTTPException(429)` from inline check is caught by `except Exception` and re-raised as 500 |
| `email_lower` assigned once at route entry | T-03-05: single assignment prevents inconsistency between rate limit key and auth service call |
| `record_failure()` in `except AuthenticationFailed` only | Failure recording must not fire on 429 (already rate-limited) or 500 (ambiguous server error) |

## Verification Results

All 7 manual verification steps passed (human checkpoint, 2026-05-12):

| Step | Test | Result |
|------|------|--------|
| 1 | Server startup + health check | 200 OK |
| 2 | Register test user | 200 with totp_secret + qr_code_uri |
| 3 | RATE-01: attempts 1–5 return 401, attempt 6 returns 429 | PASS |
| 4 | RATE-03: Retry-After: 60 header on 429 | PASS |
| 5 | RATE-02: per-username counter (ZCARD = 5 after 5 failures) | PASS |
| 6 | Other routes unaffected (login/totp, token/refresh, /me all 401) | PASS |
| 7 | RATE-04: grep RATE_LIMIT .env shows both vars | PASS |

## Requirements Satisfied

| Requirement | Description | How Satisfied |
|-------------|-------------|---------------|
| RATE-01 | Failed attempts tracked per IP, 5/60s sliding window | `require_not_rate_limited` dependency checks `rl:ip:{ip}`; `record_failure` writes it |
| RATE-02 | Failed attempts tracked per username, 5/60s sliding window | Inline `check_username_rate_limit` checks `rl:user:{email}`; `record_failure` writes it |
| RATE-03 | Exceeding threshold → 429 with Retry-After header | Both IP guard and inline username check raise `HTTPException(429, headers={"Retry-After": "60"})` |
| RATE-04 | Thresholds configurable via env vars | `RATE_LIMIT_MAX_ATTEMPTS=5`, `RATE_LIMIT_WINDOW_SECONDS=60` in `.env` and `.env.example` |
| RATE-05 | Client IP extracted safely (direct connection) | `request.client.host if request.client else "unknown"` in both dependency and route handler |

## Threat Surface Scan

No new network endpoints. Changes are internal to the existing `POST /auth/login/password` route. Redis write surface unchanged from plan 03-01.

| Threat | Disposition | Implementation |
|--------|-------------|----------------|
| T-03-05: email case-variation key bypass | mitigated | `email_lower = body.email.lower()` at route entry; all downstream uses reference `email_lower` |
| T-03-06: failure not recorded for non-existent email | mitigated | `record_failure()` called in `except AuthenticationFailed` — service raises this for both "not found" and "wrong password" |
| T-03-07: 429 swallowed by generic except | mitigated | `except HTTPException: raise` preserved; verified by import chain check |

## Self-Check: PASSED

Files modified:
- FOUND: app/auth/router.py (rate-limited login_password, verified by human)
- FOUND: .env (RATE_LIMIT_* vars appended)
- FOUND: .env.example (RATE_LIMIT_* vars with comments appended)

Commits:
- 09b345b: feat(03-02): wire rate limiting into login_password route
- be59f03: feat(03-02): add RATE_LIMIT_* vars to .env.example

Human checkpoint: PASSED 2026-05-12 — all 7 steps verified.
