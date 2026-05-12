---
phase: 03-rate-limiting-hardening
verified: 2026-05-12T00:00:00Z
status: gaps_found
score: 4/5 must-haves verified
overrides_applied: 0
gaps:
  - truth: "Client IP extracted safely: TRUSTED_PROXIES env var support OR direct connection IP"
    status: failed
    reason: "Only the direct-connection fallback path is implemented. TRUSTED_PROXIES env var does not exist in Settings, X-Forwarded-For is never read, and no proxy-aware extraction logic exists anywhere in the codebase. Both ROADMAP SC4 and REQUIREMENTS.md RATE-05 explicitly require the TRUSTED_PROXIES conditional path. Decision D-08 in CONTEXT.md deferred this as out-of-scope for the demo, but the roadmap contract was never updated to reflect that scoping decision."
    artifacts:
      - path: "app/rate_limit/dependencies.py"
        issue: "IP extraction is request.client.host only (line 45). No X-Forwarded-For parsing."
      - path: "app/auth/router.py"
        issue: "IP extraction is request.client.host only (line 79). No X-Forwarded-For parsing."
      - path: "app/core/config.py"
        issue: "TRUSTED_PROXIES field is absent from Settings class."
    missing:
      - "Add TRUSTED_PROXIES: list[str] | None = None field to Settings class in app/core/config.py"
      - "Update IP extraction logic in app/rate_limit/dependencies.py: if settings.TRUSTED_PROXIES and request.client.host in settings.TRUSTED_PROXIES, parse X-Forwarded-For header and use its first untrusted IP; otherwise fall back to request.client.host"
      - "Apply same logic in app/auth/router.py ip assignment (or extract into a shared helper)"
      - "Document TRUSTED_PROXIES in .env.example"
      - "Update roadmap SC4 to match D-08 scoping decision, OR implement the TRUSTED_PROXIES path"
human_verification:
  - test: "Confirm TOTP brute-force exposure is acceptable at demo scope"
    expected: "CR-03 in 03-REVIEW.md documents that /login/totp has no rate limiting. With a valid session token, unlimited TOTP attempts are possible. Confirm this risk is accepted for the university demo context."
    why_human: "Whether to accept the brute-force window on the TOTP endpoint is a product/scope decision. The code review flagged it as critical (CR-03) but D-04 explicitly excluded the TOTP route from rate limiting."
  - test: "Verify .env on the dev machine contains RATE_LIMIT_* vars"
    expected: "The committed .env.example contains RATE_LIMIT_MAX_ATTEMPTS=5 and RATE_LIMIT_WINDOW_SECONDS=60. The live .env on disk does not. Since .env is gitignored and pydantic-settings defaults cover the gap (int = 5, int = 60), the service works correctly. Confirm the working .env was updated locally as claimed in commit be59f03's message."
    why_human: "The .env file is gitignored and unreadable via git history. The commit message says it was updated locally, but the current on-disk .env does not contain the vars. This is a developer machine state check."
---

# Phase 3: Rate Limiting & Hardening — Verification Report

**Phase Goal:** The service blocks abusive login attempts, preventing credential stuffing and brute-force attacks by tracking failed attempts per IP and per username, with configurable thresholds and safe proxy detection.
**Verified:** 2026-05-12
**Status:** gaps_found
**Re-verification:** No — initial verification

---

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | Failed login attempts tracked per IP in Redis using sliding-window sorted set (5 attempts/60s, configurable via env vars) | VERIFIED | `check_ip_rate_limit` in service.py:24-48 uses ZREMRANGEBYSCORE → ZCARD on `rl:ip:{ip}`. `record_failure` writes to `rl:ip:{ip}`. Injected via `require_not_rate_limited` dependency into `login_password`. |
| 2 | Failed login attempts tracked per username in Redis using sliding-window sorted set (5 attempts/60s, configurable via env vars) | VERIFIED | `check_username_rate_limit` in service.py:51-75 uses same pattern on `rl:user:{email}`. Called inline in router.py:82-85 after `email_lower` normalization. `record_failure` writes to `rl:user:{email}`. |
| 3 | Requests exceeding either threshold receive 429 Too Many Requests with Retry-After header | VERIFIED | dependencies.py:48-52 raises `HTTPException(429, headers={"Retry-After": str(settings.RATE_LIMIT_WINDOW_SECONDS)})`. router.py:86-90 raises same for username path. `except HTTPException: raise` at router.py:112 ensures inline 429 is not swallowed by the generic `except Exception` handler. Human checkpoint in 03-02-SUMMARY.md confirmed steps 3 and 4 passed. |
| 4 | Client IP extracted safely: TRUSTED_PROXIES env var support OR direct connection IP | FAILED | Only `request.client.host if request.client else "unknown"` is implemented (dependencies.py:45, router.py:79). TRUSTED_PROXIES env var does not exist in Settings. No X-Forwarded-For parsing anywhere in the codebase. ROADMAP SC4 and REQUIREMENTS.md RATE-05 both require the conditional proxy-aware path. |
| 5 | Rate limit thresholds fully configurable via environment variables | VERIFIED (WARNING) | Settings class has `RATE_LIMIT_MAX_ATTEMPTS: int = 5` and `RATE_LIMIT_WINDOW_SECONDS: int = 60` (config.py:31-32). `.env.example` documents both vars. Pydantic-settings will load them from env. WARNING: the live `.env` on disk does not contain these vars, but the defaults (5/60) keep the service functional. |

**Score:** 4/5 truths verified

---

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `app/rate_limit/service.py` | check_ip_rate_limit, check_username_rate_limit, record_failure | VERIFIED | All three functions present and substantive. Correct sliding-window algorithm. nanosecond-precision ZADD member per RESEARCH Pitfall 2. |
| `app/rate_limit/dependencies.py` | require_not_rate_limited FastAPI guard | VERIFIED | Delegates to `rate_svc.check_ip_rate_limit`. Raises 429 with Retry-After. Correctly declares `request: Request` for get_redis sub-dependency wiring. |
| `app/core/config.py` | Settings with RATE_LIMIT_* fields | VERIFIED | RATE_LIMIT_MAX_ATTEMPTS: int = 5, RATE_LIMIT_WINDOW_SECONDS: int = 60 present at lines 31-32. |
| `app/auth/router.py` | login_password wired with dependency + inline username check + record_failure | VERIFIED | All three integration points confirmed: Depends(require_not_rate_limited) at line 64, check_username_rate_limit at lines 82-85, record_failure at lines 103-107. |
| `.env.example` | RATE_LIMIT_* vars documented | VERIFIED | Lines 20-24 contain both vars with descriptive comments. |
| `.env` | RATE_LIMIT_* vars set | WARNING | File exists but does not contain RATE_LIMIT vars. Functional gap is covered by Settings defaults. gitignore status confirmed (.gitignore line 1: `.env`). |

---

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| app/rate_limit/dependencies.py | app/rate_limit/service.py | `from app.rate_limit import service as rate_svc` | WIRED | Line 17 import confirmed. `rate_svc.check_ip_rate_limit` called at line 47. |
| app/rate_limit/dependencies.py | app/core/dependencies.py | `Depends(get_redis)` | WIRED | Line 22: `r: redis.Redis = Depends(get_redis)`. |
| app/rate_limit/service.py | app/core/config.py | `from app.core.config import settings` | WIRED | Line 21 import. Settings accessed at lines 43, 48, 70, 75, 98, 106. |
| app/auth/router.py → login_password | app/rate_limit/dependencies.py | `Depends(require_not_rate_limited)` | WIRED | Line 64: `_: None = Depends(require_not_rate_limited)`. Import at line 11. |
| app/auth/router.py → login_password except block | app/rate_limit/service.py | `rate_limit_service.record_failure(...)` | WIRED | Lines 103-107: called in `except service.AuthenticationFailed` block with ip, email_lower, r. |
| app/auth/router.py → login_password body | app/rate_limit/service.py check_username_rate_limit | inline per-username check | WIRED | Lines 82-85: `rate_limit_service.check_username_rate_limit(email=email_lower, r=r)`. |

---

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
|----------|---------------|--------|--------------------|--------|
| app/rate_limit/service.py check_ip_rate_limit | `count` from `r.zcard(ip_key)` | Redis sorted set `rl:ip:{ip}` | Yes — live Redis ZCARD on real sorted set | FLOWING |
| app/rate_limit/service.py record_failure | ZADD + EXPIRE | Redis sorted sets `rl:ip:{ip}` and `rl:user:{email}` | Yes — live Redis writes | FLOWING |
| app/rate_limit/dependencies.py | return value of `check_ip_rate_limit` | service.py Redis read | Yes — flows from real Redis state | FLOWING |
| app/auth/router.py login_password | `email_lower`, `ip` | `body.email.lower()` and `request.client.host` | Yes — derived from real request data | FLOWING |

---

### Behavioral Spot-Checks

Step 7b: SKIPPED — requires running Redis server and FastAPI server. Human checkpoint in 03-02-SUMMARY.md documents that all 7 end-to-end steps passed on 2026-05-12 with both services running.

---

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|------------|-------------|--------|----------|
| RATE-01 | 03-01-PLAN.md, 03-02-PLAN.md | Failed login attempts tracked per IP in Redis sorted set | SATISFIED | `check_ip_rate_limit` + `record_failure` on `rl:ip:{ip}` key |
| RATE-02 | 03-01-PLAN.md, 03-02-PLAN.md | Failed login attempts tracked per username in Redis sorted set | SATISFIED | `check_username_rate_limit` + `record_failure` on `rl:user:{email}` key |
| RATE-03 | 03-01-PLAN.md, 03-02-PLAN.md | Requests exceeding threshold return 429 with Retry-After header | SATISFIED | HTTPException(429) with Retry-After in both dependencies.py and router.py |
| RATE-04 | 03-01-PLAN.md, 03-02-PLAN.md | Thresholds configurable via environment variables | SATISFIED | RATE_LIMIT_MAX_ATTEMPTS and RATE_LIMIT_WINDOW_SECONDS in Settings with env-override support |
| RATE-05 | 03-01-PLAN.md, 03-02-PLAN.md | Client IP extracted safely — trusted proxy list or direct connection IP | BLOCKED | Only the direct-connection fallback is implemented. TRUSTED_PROXIES env var path is absent. D-08 explicitly deferred it, but the roadmap contract and REQUIREMENTS.md were not updated to reflect that scoping decision. |

---

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| app/rate_limit/service.py | 98-100 | Dual `time.time_ns()` calls — `now_ms` and `member` computed from separate calls | Warning | Score and member timestamp may straddle a millisecond boundary. Functional impact is nil (pruning uses scores only) but is cosmetically inconsistent. See 03-REVIEW.md WR-02. |
| app/rate_limit/service.py | 106 | `r.expire(key, int(settings.RATE_LIMIT_WINDOW_SECONDS))` resets TTL on every failure | Warning | Under sustained attack, key TTL resets on each attempt, causing indefinite lockout while attacker is active. A legitimate user targeted by an attacker remains locked out as long as probe continues. See 03-REVIEW.md WR-01. |
| app/rate_limit/dependencies.py / router.py | 51, 89 | `Retry-After` always returns full window seconds, not remaining seconds | Warning | RFC 6585 violation — client told to wait 60s even if only 1s remains in the window. See 03-REVIEW.md CR-02. |

No stub indicators found. All anti-patterns found are code-quality issues already documented in the code review (03-REVIEW.md), not blockers for the rate-limiting goal.

---

### Human Verification Required

#### 1. TOTP brute-force risk acceptance

**Test:** Read 03-REVIEW.md CR-03 (lines 103-125). An attacker with a valid session token from `POST /auth/login/password` can make unlimited TOTP guesses at `POST /auth/login/totp`. With 1,000,000 possible codes and a 5-minute session window, brute force is feasible.
**Expected:** A conscious decision: either (a) accept this for demo scope and add a note to the project threat model, or (b) add a per-session-token attempt counter in Redis as described in CR-03.
**Why human:** D-04 explicitly excluded the TOTP route from rate limiting. This is a product/scope tradeoff that only the project team can accept or reject.

#### 2. Live .env RATE_LIMIT vars confirmation

**Test:** Run `grep RATE_LIMIT .env` on the developer machine where the server is run.
**Expected:** Two lines: `RATE_LIMIT_MAX_ATTEMPTS=5` and `RATE_LIMIT_WINDOW_SECONDS=60`.
**Why human:** `.env` is gitignored. The on-disk file lacks these vars. Since pydantic-settings defaults cover the gap the service works, but the commit message for be59f03 claims the local `.env` was updated. Confirm whether the update was actually applied or only the `.env.example` was changed.

---

### Gaps Summary

**1 gap blocking full goal achievement:**

**TRUSTED_PROXIES / X-Forwarded-For path (SC4 / RATE-05):** The phase goal explicitly states "safe proxy detection" and the roadmap SC4 requires conditional `TRUSTED_PROXIES` env var support with X-Forwarded-For validation. The implementation only uses `request.client.host` — the fallback path for when no proxy is configured. The planning team deliberately narrowed scope via decision D-08 ("IP = request.client.host only. No X-Forwarded-For parsing, no TRUSTED_PROXIES env var") but did not update the roadmap success criteria or requirements to reflect this.

This is either a documentation gap (the roadmap SC4 wording was not updated to match the scoping decision) or an implementation gap (the proxy-aware path was not built). Either needs resolution:

- **Option A — Accept the scope reduction:** Update ROADMAP.md SC4 and REQUIREMENTS.md RATE-05 to remove the TRUSTED_PROXIES requirement and mark D-08 as the accepted deviation. Then re-verify; SC4 will pass.
- **Option B — Implement TRUSTED_PROXIES:** Add the `TRUSTED_PROXIES` field to Settings and implement the conditional extraction logic. Estimated 30-45 minutes of work.

For the demo context (local or university server with no reverse proxy), the current implementation is functionally correct and safe. The gap is against the stated contract, not against the runtime behavior.

---

_Verified: 2026-05-12_
_Verifier: Claude (gsd-verifier)_
