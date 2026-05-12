# Requirements: Secure Authentication Service

**Version:** v1  
**Defined:** 2026-05-10  
**Status:** Approved

---

## v1 Requirements

### Infrastructure (INFRA)

- [x] **INFRA-01**: SQLite database is initialized with User schema via Alembic migration (not metadata.create_all())
- [x] **INFRA-02**: Redis client is connected, health-checked, and available via FastAPI dependency injection
- [x] **INFRA-03**: FastAPI application skeleton exists with lifespan events, DI framework, and config loading from environment variables
- [x] **INFRA-04**: Argon2id hashing is configured using RFC 9106 LOW_MEMORY profile and benchmarked at startup to verify 40–100ms latency
- [x] **INFRA-05**: A `GET /health` endpoint returns 200 with SQLite and Redis connectivity status

### Authentication (AUTH)

- [x] **AUTH-01**: User can register by providing email + password; the password is stored as an Argon2id hash with a unique salt; a TOTP secret is generated and returned as both a raw secret and a QR code URI (otpauth://)
- [x] **AUTH-02**: User can initiate login by submitting email + password via `POST /auth/login/password`; on success, a cryptographically random 256-bit temporary session token is stored in Redis with a 5-minute TTL and returned to the client
- [x] **AUTH-03**: User can complete login by submitting the temporary session token + current TOTP code via `POST /auth/login/totp`; on success, a stateless JWT access token (15 min TTL) and an opaque refresh token (7 day TTL, stored in Redis) are returned
- [x] **AUTH-04**: TOTP verification uses constant-time comparison (`hmac.compare_digest()`) to prevent timing attacks
- [x] **AUTH-05**: Each TOTP code can only be used once per user within its 30-second validity window (Redis-backed replay prevention)
- [x] **AUTH-06**: The temporary session token from `POST /auth/login/password` is deleted from Redis immediately after successful TOTP verification (single-use enforcement)
- [x] **AUTH-07**: User can refresh their access token by submitting a valid refresh token to `POST /auth/token/refresh`; a new access token and new refresh token are issued; the old refresh token is invalidated
- [x] **AUTH-08**: User can log out by submitting a valid refresh token to `POST /auth/logout`; the refresh token is deleted from Redis
- [x] **AUTH-09**: User can retrieve their own profile by calling `GET /auth/me` with a valid JWT in the Authorization header
- [x] **AUTH-10**: All authentication error responses use generic messages that do not reveal whether an email exists or which factor failed

### Rate Limiting (RATE)

- [x] **RATE-01**: Failed login attempts are tracked per IP address in Redis using a sliding-window sorted set (5 attempts per 60-second window)
- [x] **RATE-02**: Failed login attempts are tracked per username in Redis using a sliding-window sorted set (5 attempts per 60-second window)
- [x] **RATE-03**: Requests exceeding either threshold receive a `429 Too Many Requests` response with a `Retry-After` header
- [x] **RATE-04**: Rate limit thresholds and window duration are configurable via environment variables
- [x] **RATE-05**: The client IP is extracted safely using the direct connection IP (`request.client.host`). No reverse proxy in the demo deployment (D-08: TRUSTED_PROXIES / X-Forwarded-For scoped out for local/university server context)

---

## v2 Requirements (Deferred)

- TOTP backup codes (8 single-use fallback codes) — adds complexity, optional for demo
- Refresh token reuse detection with token family tracking — security enhancement
- Progressive account lockout with backoff (1m → 5m → 15m) — UX improvement
- Security event logging to structured output — observability enhancement
- Password strength enforcement (12+ chars, mixed case) — basic already in INFRA-04 benchmark, policy in AUTH-01
- `DELETE /auth/sessions` — invalidate all sessions for a user (logout everywhere)

---

## Out of Scope

- Email verification flow — not in proposal objectives
- Password reset / forgot password — not in proposal objectives
- OAuth / social login (Google, GitHub) — not in proposal objectives
- Web frontend / UI — REST API only per user decision
- Role-based access control (RBAC) — outside project scope
- Multi-device session management — out of scope for demo
- Persistent cloud deployment / hosting — demo is local or university server
- SMS / push MFA — proposal specifies TOTP only

---

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| INFRA-01 | Phase 1 | Complete (01-02) |
| INFRA-02 | Phase 1 | Pending |
| INFRA-03 | Phase 1 | Pending |
| INFRA-04 | Phase 1 | Pending |
| INFRA-05 | Phase 1 | Pending |
| AUTH-01 | Phase 2 | Pending |
| AUTH-02 | Phase 2 | Pending |
| AUTH-03 | Phase 2 | Pending |
| AUTH-04 | Phase 2 | Pending |
| AUTH-05 | Phase 2 | Pending |
| AUTH-06 | Phase 2 | Pending |
| AUTH-07 | Phase 2 | Pending |
| AUTH-08 | Phase 2 | Pending |
| AUTH-09 | Phase 2 | Pending |
| AUTH-10 | Phase 2 | Pending |
| RATE-01 | Phase 3 | Pending |
| RATE-02 | Phase 3 | Pending |
| RATE-03 | Phase 3 | Pending |
| RATE-04 | Phase 3 | Pending |
| RATE-05 | Phase 3 | Pending |
