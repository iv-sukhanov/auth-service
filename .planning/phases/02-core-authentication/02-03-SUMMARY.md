---
phase: 02-core-authentication
plan: "03"
subsystem: auth-router
tags: [fastapi, router, http, auth, jwt, totp, argon2]
dependency_graph:
  requires: [02-01, 02-02]
  provides: [auth-http-layer]
  affects: [app/main.py, app/auth/router.py]
tech_stack:
  added: []
  patterns: [APIRouter, include_router, Depends, HTTPException, request.app.state]
key_files:
  created:
    - app/auth/router.py
  modified:
    - app/main.py
decisions:
  - prefix="/auth" set in include_router call (not in APIRouter) for reusability
  - argon2_hasher retrieved via request.app.state to avoid circular imports
  - Generic 401 messages at each stage prevent factor enumeration (AUTH-10, D-12)
metrics:
  duration: "10 minutes"
  completed: "2026-05-11"
  tasks_completed: 2
  files_modified: 2
---

# Phase 2 Plan 03: Auth Router Summary

**One-liner:** FastAPI APIRouter with 6 auth routes (register, login/password, login/totp, token/refresh, logout, me) mounted at /auth prefix — wires service layer to HTTP.

## Tasks Completed

| Task | Description | Commit |
|------|-------------|--------|
| 1 | Create app/auth/router.py with all 6 auth routes | ffdef7e |
| 2 | Mount auth router at /auth prefix in app/main.py | 5a926a8 |

## What Was Built

### app/auth/router.py

Thin HTTP controller that translates requests to service calls and maps service exceptions to HTTP status codes. Contains no business logic, crypto, or direct Redis/DB access.

Routes:
- `POST /auth/register` — calls `service.register_user`, returns totp_secret/totp_uri/totp_qr; UserAlreadyExists → 400
- `POST /auth/login/password` — calls `service.login_password`; AuthenticationFailed → 401 "Invalid email or password" (no enumeration)
- `POST /auth/login/totp` — calls `service.login_totp`; AuthenticationFailed → 401 "Invalid session token or TOTP code" (no factor leak)
- `POST /auth/token/refresh` — calls `service.refresh_access_token`; AuthenticationFailed → 401
- `POST /auth/logout` — calls `service.logout`; always returns 200
- `GET /auth/me` — protected by `Depends(get_current_user)`; returns user profile

Security design (threat model mitigations):
- T-02-13 mitigated: login_password and login_totp have distinct 401 messages covering different stages — no single-stage factor revealed
- T-02-15 mitigated: get_current_user handles ExpiredSignatureError → 401 with explicit algorithm validation
- Argon2 hasher obtained from `request.app.state.argon2_hasher` (set in lifespan benchmark)

### app/main.py

Two minimal changes:
1. Import: `from app.auth.router import router as auth_router`
2. Mount: `app.include_router(auth_router, prefix="/auth")`

The /health endpoint, lifespan function, and _benchmark_argon2 function are completely unchanged.

## Verification Results

```
python -c "from app.auth.router import router; routes = [r.path for r in router.routes]; print(routes)"
# ['/register', '/login/password', '/login/totp', '/token/refresh', '/logout', '/me']

python -c "from app.main import app; routes=[r.path for r in app.routes]; assert '/auth/register' in routes, routes; print('routes OK')"
# routes OK
```

## Deviations from Plan

None — plan executed exactly as written.

## Known Stubs

None. All routes wire directly to service functions; no placeholder data.

## Threat Flags

None. No new network surface beyond the six routes described in the plan's threat model.

## Self-Check: PASSED

- app/auth/router.py: FOUND
- app/main.py contains include_router: FOUND
- Commit ffdef7e: FOUND
- Commit 5a926a8: FOUND
