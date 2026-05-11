---
phase: 02-core-authentication
plan: "02"
subsystem: auth-service-layer
tags:
  - authentication
  - argon2id
  - totp
  - jwt
  - redis
  - security
dependency_graph:
  requires:
    - 02-01  # JWT config fields in Settings, all 10 auth schemas
  provides:
    - auth service layer (register_user, login_password, login_totp, refresh_access_token, logout)
    - JWT bearer dependency (get_current_user)
  affects:
    - 02-03  # auth router will wire these service functions to HTTP endpoints
tech_stack:
  added:
    - qrcode[pil]>=8.0 (QR code PNG generation for TOTP provisioning URI)
    - pillow (transitive dependency of qrcode[pil])
  patterns:
    - Two-step login: password → 256-bit session token → TOTP → JWT + refresh token
    - hmac.compare_digest() for constant-time TOTP boolean comparison
    - TOTP replay prevention via Redis totp_used:{user_id}:{totp_code} key (30s TTL)
    - Opaque refresh token rotation (new stored before old deleted)
    - JWT algorithm pinned to HS256 via algorithms=[settings.JWT_ALGORITHM]
key_files:
  created:
    - app/auth/service.py
    - app/auth/dependencies.py
  modified:
    - pyproject.toml (added qrcode[pil] dependency)
decisions:
  - "TOTP replay key set BEFORE JWT issuance — prevents retry-with-same-code even if token issuance fails (Pitfall 6)"
  - "hmac.compare_digest(str(is_valid), str(True)) for constant-time TOTP result comparison — PyOTP.verify() boolean result compared in constant time"
  - "Both email-not-found and password-wrong paths raise same AuthenticationFailed — prevents email enumeration (AUTH-10, D-12)"
  - "refresh_access_token stores new token before deleting old — reduces (but does not eliminate) race condition window; documented acceptable risk for demo scale"
  - "get_current_user returns HTTP 404 if user deleted after token issuance — distinct from 401 invalid token"
metrics:
  duration: "~15 minutes"
  completed: "2026-05-11"
  tasks_completed: 2
  tasks_total: 2
  files_created: 2
  files_modified: 1
---

# Phase 2 Plan 02: Authentication Service Layer Summary

**One-liner:** Argon2id + TOTP two-step login with constant-time comparisons, Redis replay prevention, and HS256-pinned JWT issuance via opaque session/refresh token lifecycle.

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Create app/auth/service.py with all five auth functions | c3cccbb | app/auth/service.py, pyproject.toml |
| 2 | Create app/auth/dependencies.py with get_current_user() | 4dbedfb | app/auth/dependencies.py |

## What Was Built

### app/auth/service.py

Five authentication functions implementing the complete service layer:

- **register_user**: Duplicate email check, Argon2id hash (RFC_9106_LOW_MEMORY), TOTP secret generation (base32), provisioning URI construction, QR code PNG base64-encoded, User row flushed to DB.
- **login_password**: Email lookup, Argon2id constant-time verify (both VerifyMismatchError and InvalidHashError raise AuthenticationFailed), 256-bit URL-safe session token stored in Redis (`session:{token}` → user_id, 300s TTL).
- **login_totp**: Session token Redis lookup, TOTP verification with `hmac.compare_digest(str(is_valid), str(True))`, replay prevention via `totp_used:{user_id}:{totp_code}` key (30s TTL, set BEFORE token issuance), session token deletion, HS256 JWT issuance + opaque refresh token (7-day TTL).
- **refresh_access_token**: Opaque refresh token lookup, user existence verification, new access token issuance, new refresh token stored before old deleted (race mitigation), old token invalidated.
- **logout**: Idempotent `redis_client.delete(f"refresh:{refresh_token}")`.

Two custom exceptions:
- `AuthenticationFailed` — all failure paths; router maps to HTTP 401 with generic message (no factor leak)
- `UserAlreadyExists` — duplicate email on registration; router maps to HTTP 409

### app/auth/dependencies.py

`get_current_user()` FastAPI dependency:
- `HTTPBearer(auto_error=True)` auto-rejects missing/malformed Authorization header
- `jwt.decode(token, key, algorithms=[settings.JWT_ALGORITHM])` — algorithm pinned to `["HS256"]`, header `alg` field never consulted
- `ExpiredSignatureError` and `InvalidTokenError` both raise HTTP 401 (no specifics)
- Returns `User` ORM object; raises HTTP 404 if user deleted after token issuance

## Security Invariants Applied

| CLAUDE.md Rule | Implementation |
|----------------|----------------|
| `hmac.compare_digest()` for secrets | `hmac.compare_digest(str(is_valid), str(True))` in login_totp |
| Argon2id with RFC_9106_LOW_MEMORY | Hasher injected from `app.state.argon2_hasher` (benchmarked at startup) |
| TOTP single-use per window (30s TTL) | `redis_client.setex(replay_key, 30, "used")` before JWT issuance |
| 256-bit random session tokens | `secrets.token_urlsafe(32)` = 256-bit entropy |
| Never expose which factor failed | All failure paths raise `AuthenticationFailed` → identical 401 |
| JWT algorithm explicitly validated | `algorithms=[settings.JWT_ALGORITHM]` always passed to `jwt.decode` |

## Threat Model Coverage

All threats from plan's STRIDE register are mitigated in implementation:

| Threat | Status |
|--------|--------|
| T-02-04: Email enumeration in login_password | Mitigated — identical AuthenticationFailed for both paths |
| T-02-05: Timing attack on TOTP | Mitigated — hmac.compare_digest on boolean result |
| T-02-06: TOTP replay | Mitigated — Redis key set before JWT; 30s TTL |
| T-02-07: Session token reuse after TOTP | Mitigated — redis_client.delete(session:...) on success |
| T-02-08: JWT alg substitution (alg:none) | Mitigated — algorithms=["HS256"] pinned |
| T-02-09: Argon2 timing attack | Mitigated — argon2-cffi internal constant-time; both exceptions same path |
| T-02-10: Forged JWT | Mitigated — HMAC-SHA256 verification + algorithm pinned |
| T-02-11: Refresh token race (concurrent) | Accepted — documented in service.py; demo scale acceptable |
| T-02-12: Session token existence leak | Accepted — 401 for all failure cases; no distinction |

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Missing `qrcode` dependency**
- **Found during:** Task 1 — `register_user` uses `qrcode` module per plan spec
- **Issue:** `qrcode` not in pyproject.toml; `ModuleNotFoundError` on import
- **Fix:** Installed `qrcode[pil]>=8.0` (includes Pillow for PNG rendering); added to `pyproject.toml` dependencies
- **Files modified:** pyproject.toml
- **Commit:** c3cccbb (included in Task 1 commit)

## Known Stubs

None — all functions are fully implemented with real logic. No hardcoded placeholders.

## Self-Check: PASSED

- app/auth/service.py: FOUND
- app/auth/dependencies.py: FOUND
- Commit c3cccbb: FOUND
- Commit 4dbedfb: FOUND
- All 11 acceptance criteria: PASSED (verified by inline check script)
