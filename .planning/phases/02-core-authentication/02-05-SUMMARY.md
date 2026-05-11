---
phase: 02-core-authentication
plan: "05"
subsystem: auth
tags: [security, bug-fix, totp, jwt, timing-oracle, replay-attack, information-leak]
dependency_graph:
  requires: [02-03, 02-04]
  provides: [secure-totp-replay-window, secure-register-timing, clean-jwt-error-responses]
  affects: [app/auth/service.py, app/auth/dependencies.py]
tech_stack:
  added: []
  patterns: [hash-before-query, merged-exception-handler, extended-replay-ttl]
key_files:
  modified:
    - app/auth/service.py
    - app/auth/dependencies.py
decisions:
  - "TOTP replay key TTL extended to 90s to cover full valid_window=1 span (3 x 30s windows)"
  - "Argon2 hash moved before duplicate-email query to equalise registration response time"
  - "ExpiredSignatureError merged with InvalidTokenError into single exception handler"
  - "404 replaced by 401 for deleted-user token lookup"
metrics:
  duration: "~15 minutes"
  completed_date: "2026-05-11"
  tasks_completed: 2
  tasks_total: 2
  files_modified: 2
---

# Phase 2 Plan 05: Security Gap Closure Summary

**One-liner:** Five exploitable security bugs closed — replay window fixed (90s TTL), timing oracle eliminated (hash-before-query), and JWT error responses unified to prevent token probing.

---

## Tasks Completed

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Fix three security bugs in service.py (CR-01, CR-02, CR-04) | f74cb24 | app/auth/service.py |
| 2 | Fix two information leaks in dependencies.py (CR-03, WR-01) | 6ec8d33 | app/auth/dependencies.py |

---

## Changes Made

### app/auth/service.py — Three fixes

**CR-04 (AUTH-10): Timing oracle on registration closed**

Moved `hasher.hash(password)` before `db.query(User).filter(User.email == email).first()`. Both "email taken" and "new email" code paths now spend ~50ms on Argon2 before any DB query, equalising response time and preventing email enumeration via timing.

**CR-02 (AUTH-04): Redundant boolean hmac wrapper removed**

Replaced:
```python
is_valid = totp.verify(totp_code, valid_window=1)
if not hmac.compare_digest(str(is_valid), str(True)):
```
With:
```python
if not totp.verify(totp_code, valid_window=1):
```
PyOTP.verify() performs constant-time comparison of the actual TOTP code strings internally. Wrapping the boolean result in an outer `compare_digest` call provides zero additional timing protection — the security-critical comparison already happened inside PyOTP. The `import hmac` line was removed as it is no longer referenced in executable code.

**CR-01 (AUTH-05): Replay key TTL extended from 30s to 90s**

`redis_client.setex(replay_key, 30, "used")` changed to `redis_client.setex(replay_key, 90, "used")`.

`totp.verify(valid_window=1)` accepts codes from the previous, current, and next 30-second TOTP windows — a span of up to 90 seconds. A 30s TTL left the preceding and following windows unprotected, allowing replay within those periods. This fix intentionally overrides the literal "30s" value stated in CLAUDE.md and CONTEXT.md D-10; the security intent (single-use per window) is preserved and strengthened.

### app/auth/dependencies.py — Two fixes

**WR-01 (AUTH-10): JWT exception handlers merged**

Replaced two separate `except` clauses (one for `ExpiredSignatureError` returning `"Token has expired"`, one for `InvalidTokenError` returning `"Invalid token"`) with a single merged clause:
```python
except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
```
Returning a distinct detail string for expired tokens is an information leak: an attacker can distinguish expired valid tokens from forged tokens, enabling targeted attacks.

**CR-03 (AUTH-10): 404 replaced with 401 for deleted-user lookup**

Changed `status.HTTP_404_NOT_FOUND` with detail `"User not found"` to `status.HTTP_401_UNAUTHORIZED` with detail `"Invalid token"` for the case where a JWT's user no longer exists in the database. A 404 response reveals that the token was cryptographically valid (the server successfully decoded it and performed a DB lookup). 401 is indistinguishable from any other token rejection path.

---

## Verification Results

All acceptance criteria passed:

| Check | Result |
|-------|--------|
| `grep "setex(replay_key, 90" app/auth/service.py` | PASS — matches |
| `grep "setex(replay_key, 30" app/auth/service.py` | PASS — no match |
| `compare_digest(str(is_valid)` not in service.py | PASS — not found |
| `hmac.compare_digest` not in service.py (executable lines) | PASS — not found |
| hash_pos < query_pos in register_user | PASS — CR-04 confirmed |
| `grep "Token has expired" app/auth/dependencies.py` | PASS — no match |
| `grep "HTTP_404_NOT_FOUND" app/auth/dependencies.py` | PASS — no match |
| `grep "User not found" app/auth/dependencies.py` | PASS — no match |
| `python -c "import app.auth.service"` | PASS — no errors |
| `python -c "import app.auth.dependencies"` | PASS — no errors |

---

## Requirements Satisfied

- **AUTH-04** — TOTP verification uses PyOTP's internal constant-time comparison; boolean wrapper removed (CR-02)
- **AUTH-05** — Replay key TTL covers full valid_window=1 acceptance span of 90s (CR-01)
- **AUTH-10** — All four information leak paths closed: registration timing (CR-04), JWT error strings (WR-01), deleted-user status code (CR-03)

---

## Deviations from Plan

### Auto-applied security rule override

**CR-01 TTL value (overrides CLAUDE.md literal):**

CLAUDE.md states "TOTP codes must be single-use per window — track in Redis with 30s TTL." This plan explicitly overrides the literal 30s value with 90s, as documented in VERIFICATION.md CR-01. The security intent of the rule (single-use per acceptance window) is preserved; the 30s literal was incorrect given `valid_window=1`. This is a clarifying fix, not a policy violation.

No other deviations. Plan executed as written.

---

## Known Stubs

None. Both files modified are pure logic with no UI rendering or placeholder data.

---

## Threat Flags

No new threat surface introduced. This plan closes existing threats documented in the plan's threat model (T-02-CR01 through T-02-WR01).

---

## Self-Check: PASSED

- `app/auth/service.py` — exists and verified via grep checks
- `app/auth/dependencies.py` — exists and verified via grep checks
- Commit f74cb24 — confirmed in git log
- Commit 6ec8d33 — confirmed in git log
