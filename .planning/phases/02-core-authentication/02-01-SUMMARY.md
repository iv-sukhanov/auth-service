---
phase: 02-core-authentication
plan: 01
subsystem: auth-config-schemas
tags: [settings, jwt, pydantic, schemas, configuration]
dependency_graph:
  requires: [01-infrastructure]
  provides: [jwt-settings, auth-schemas]
  affects: [02-02, 02-03, 02-04]
tech_stack:
  added: [pydantic[email], email-validator]
  patterns: [pydantic-settings, pydantic-basemodel]
key_files:
  created:
    - app/auth/schemas.py
  modified:
    - app/core/config.py
    - .env.example
    - .env
    - pyproject.toml
decisions:
  - JWT_SECRET_KEY has no default value (required env var) — forces explicit configuration and prevents accidental use of a weak key
  - JWT_ALGORITHM defaults to HS256 string constant — Wave 2 jwt.decode always passes algorithms=["HS256"] explicitly, never trusting token header (D-06)
  - email-validator added to pyproject.toml as pydantic[email] extra — required for EmailStr fields in RegisterRequest and LoginPasswordRequest
metrics:
  duration: "4 minutes"
  completed: "2026-05-11"
  tasks_completed: 2
  files_changed: 5
---

# Phase 2 Plan 01: JWT Settings and Auth Schemas Summary

**One-liner:** Extended Settings singleton with four JWT config fields (HS256/15m/7d) and created all ten Pydantic request/response models for the auth endpoint layer.

---

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Extend Settings with JWT fields and update .env.example | d54c529 | app/core/config.py, .env.example, .env |
| 2 | Create app/auth/__init__.py and app/auth/schemas.py | e206b07 | app/auth/schemas.py, pyproject.toml |

---

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Missing email-validator package**
- **Found during:** Task 2
- **Issue:** `pydantic.EmailStr` requires the `email-validator` package, which was not installed or declared in pyproject.toml. Import of `app.auth.schemas` failed with `ImportError: email-validator is not installed`.
- **Fix:** Installed `pydantic[email]` and added `"pydantic[email]"` to `dependencies` in pyproject.toml.
- **Files modified:** pyproject.toml
- **Commit:** e206b07

---

## Threat Surface Scan

| Flag | File | Description |
|------|------|-------------|
| threat_flag: information_disclosure | .env | JWT_SECRET_KEY placeholder committed via .env — but .env is gitignored (T-02-01 mitigated) |

No new threat surface beyond what the plan's threat model identified.

---

## Known Stubs

None — this plan creates configuration and schema definitions only; no data flows to UI or endpoints yet. All schemas will be wired in Wave 2 plans (02-02, 02-03, 02-04).

---

## Self-Check: PASSED

- app/core/config.py — FOUND
- app/auth/__init__.py — FOUND (pre-existing from Phase 1)
- app/auth/schemas.py — FOUND
- .env.example — FOUND with JWT_SECRET_KEY
- Commits d54c529, e206b07 — FOUND in git log
