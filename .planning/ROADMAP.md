# Secure Authentication Service Roadmap

**Version:** 1  
**Created:** 2026-05-10  
**Granularity:** COARSE  
**Total v1 Requirements:** 20 (all mapped)

---

## Phases

- [x] **Phase 1: Infrastructure** - Database, Redis, FastAPI skeleton, and health check (no auth logic)
- [x] **Phase 2: Core Authentication** - User registration, two-step login, tokens, and security hardening
- [x] **Phase 3: Rate Limiting & Hardening** - Abuse mitigation via IP and account-based rate limiting

---

## Phase Details

### Phase 1: Infrastructure

**Goal:** Establish a secure, fully operational foundation for all authentication logic. Service can verify database and cache connectivity, enforce cryptographic baselines, and inject dependencies into subsequent phases.

**Depends on:** Nothing (foundation phase)

**Requirements:** INFRA-01, INFRA-02, INFRA-03, INFRA-04, INFRA-05

**Success Criteria** (what must be TRUE):
1. A `GET /health` endpoint returns 200 with SQLite and Redis connectivity status
2. SQLite database is initialized via Alembic migration (User schema is created, not via metadata.create_all())
3. Redis client is connected and available via FastAPI dependency injection
4. Argon2id password hashing is configured per RFC 9106 LOW_MEMORY profile and verified at startup to meet 40-100ms latency requirement
5. FastAPI application skeleton includes lifespan events, DI framework, and environment-based configuration loading

**Plans:** 3 plans

Plans:
- [x] 01-01-PLAN.md — Project scaffold: pyproject.toml, directory structure, pydantic-settings config singleton
- [x] 01-02-PLAN.md — Database layer: sync SQLAlchemy engine (WAL mode), User model, Alembic init + initial migration
- [x] 01-03-PLAN.md — App wiring: FastAPI lifespan, Argon2 benchmark, Redis init, get_db/get_redis DI, /health endpoint

---

### Phase 2: Core Authentication

**Goal:** Users can securely obtain a JWT only by passing both an Argon2id password check and a TOTP code. All authentication endpoints are implemented with constant-time comparisons, generic error messages, and session-based temporal separation.

**Depends on:** Phase 1

**Requirements:** AUTH-01, AUTH-02, AUTH-03, AUTH-04, AUTH-05, AUTH-06, AUTH-07, AUTH-08, AUTH-09, AUTH-10

**Success Criteria** (what must be TRUE):
1. User can register with email and password; the password is hashed with Argon2id and a unique salt; a TOTP secret is generated and returned as QR code URI and raw secret
2. User can initiate login by submitting email and password, receiving a temporary 256-bit session token stored in Redis with 5-minute TTL (single-use enforcement)
3. User can complete login by submitting the temporary session token and a TOTP code, receiving a stateless JWT access token (15 min TTL) and a Redis-backed refresh token (7 day TTL)
4. User can refresh their JWT by submitting a refresh token, receiving a new access token and a new refresh token; the old refresh token is invalidated
5. User can log out by submitting a refresh token, which is deleted from Redis immediately
6. TOTP codes are verified using constant-time comparison (`hmac.compare_digest()`) and can only be used once per user within their 30-second validity window (Redis-backed replay prevention)
7. All authentication error responses use generic messages that do not reveal whether an email exists or which factor failed
8. User can retrieve their profile via `GET /auth/me` with a valid JWT in the Authorization header

**Plans:** 5 plans

Plans:
**Wave 1**
- [x] 02-01-PLAN.md — Config extension (JWT settings) + Pydantic schemas for all auth endpoints

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 02-02-PLAN.md — Authentication service layer (service.py) + JWT bearer dependency (dependencies.py)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 02-03-PLAN.md — Auth router with all 6 routes + mount router in main.py
- [x] 02-04-PLAN.md — qrcode dependency install + end-to-end manual verification of all 10 AUTH requirements

**Wave 4** *(gap closure — blocked on Wave 3 completion)*
- [x] 02-05-PLAN.md — Security gap closure: fix CR-01 (replay TTL), CR-02 (hmac misuse), CR-03 (404→401), CR-04 (timing oracle), WR-01 (JWT error strings)

**Cross-cutting constraints:**
- All service functions use `app.state.argon2_hasher` (Phase 1 lifespan, RFC_9106_LOW_MEMORY)
- All token/TOTP comparisons use `hmac.compare_digest()`
- All auth failures raise `AuthenticationFailed` → identical generic 401 message

---

### Phase 3: Rate Limiting & Hardening

**Goal:** The service blocks abusive login attempts, preventing credential stuffing and brute-force attacks by tracking failed attempts per IP and per username, with configurable thresholds and safe proxy detection.

**Depends on:** Phase 2

**Requirements:** RATE-01, RATE-02, RATE-03, RATE-04, RATE-05

**Success Criteria** (what must be TRUE):
1. Failed login attempts are tracked per IP address in Redis using a sliding-window sorted set (5 attempts per 60-second window configured by environment variables)
2. Failed login attempts are tracked per username in Redis using a sliding-window sorted set (5 attempts per 60-second window configured by environment variables)
3. Requests exceeding either threshold receive a `429 Too Many Requests` response with a `Retry-After` header, blocking further login attempts until the window resets
4. Client IP is extracted safely using the direct connection IP (`request.client.host`). TRUSTED_PROXIES / X-Forwarded-For scoped out for demo deployment (D-08: local/university server, no reverse proxy)
5. Rate limit thresholds and window duration are fully configurable via environment variables, allowing demo customization without code changes

**Plans:** 2 plans

Plans:
**Wave 1**
- [x] 03-01-PLAN.md — Settings extension (RATE_LIMIT_*) + app/rate_limit/service.py + app/rate_limit/dependencies.py

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 03-02-PLAN.md — Router integration: inject dependency + inline username check + record_failure() + .env updates + verification checkpoint

---

## Progress

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Infrastructure | 3/3 | Complete | 2026-05-10 |
| 2. Core Authentication | 5/5 | Complete | 2026-05-11 |
| 3. Rate Limiting & Hardening | 2/2 | Complete | 2026-05-12 |

---

## Coverage Summary

**Total Requirements Mapped:** 20/20 ✓

| Category | Count | Phase |
|----------|-------|-------|
| Infrastructure (INFRA) | 5 | Phase 1 |
| Authentication (AUTH) | 10 | Phase 2 |
| Rate Limiting (RATE) | 5 | Phase 3 |

**No orphaned requirements. All v1 requirements assigned to exactly one phase.**
