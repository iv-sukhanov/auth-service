# Project State: Secure Authentication Service

**Last Updated:** 2026-05-11  
**Current Phase:** Phase 2: Core Authentication — 4 plans ready to execute  
**Milestone:** v1 Feature Delivery

---

## Project Reference

**Core Value:** A user can only obtain a valid JWT by passing both an Argon2id password check and a TOTP code — making credential-stuffing, brute-force, and replay attacks ineffective.

**Current Focus:** Infrastructure foundation (Phase 1) and core authentication flow (Phase 2) to deliver a working demo.

---

## Current Position

**Status:** Phase 2 planned — 4 plans verified, ready to execute (Wave 1 → Wave 2 → Wave 3).

**Roadmap Structure:**
- Phase 1: Infrastructure (5 requirements) — COMPLETE
- Phase 2: Core Authentication (10 requirements) — PLANNED (4 plans, 3 waves)
- Phase 3: Rate Limiting & Hardening (5 requirements)

**Progress:** 5/20 requirements satisfied (INFRA-01..05) — Phase 2 plan 02-03 complete (auth router + main.py mount). AUTH-01..AUTH-10 fully wired through router; satisfy after end-to-end verification (02-04).

```
[==============                                     ] 28% (5/20 requirements, router wired — e2e verification pending)
```

---

## Performance Metrics

| Metric | Baseline | Target | Current |
|--------|----------|--------|---------|
| Requirements Mapped | - | 20/20 | 20/20 ✓ |
| Phases Identified | - | 3 | 3 ✓ |
| Success Criteria Defined | - | 2-5 per phase | 5, 8, 5 ✓ |
| Orphaned Requirements | - | 0 | 0 ✓ |

---

## Accumulated Context

### Decisions Made

| Decision | Rationale | Status |
|----------|-----------|--------|
| Phase 1: Infrastructure only | Hard constraint from user; de-risks all auth logic | Confirmed |
| setuptools.build_meta as build-backend | setuptools.backends.legacy not available in current pip/setuptools; build_meta is the stable entry point | Confirmed (01-01) |
| .env committed with placeholder values | Enables local dev out of box; gitignored to prevent real secret leaks (T-01-01) | Confirmed (01-01) |
| WAL mode via SQLAlchemy event listener | Fires on every new DBAPI connection — survives pool recycling; safer than one-time pragma (T-02-01) | Confirmed (01-02) |
| alembic.ini retains placeholder sqlalchemy.url | Real DATABASE_URL injected at runtime via config.set_main_option(); credentials never committed (T-02-02) | Confirmed (01-02) |
| Schema exclusively managed by Alembic | No metadata.create_all() anywhere; INFRA-01 requirement enforced (T-02-03) | Confirmed (01-02) |
| COARSE granularity (3 phases) | Natural grouping: INFRA → AUTH → RATE; aligns with research | Confirmed |
| Argon2id RFC_9106_LOW_MEMORY | Proposed in research; benchmarked at startup to 40-100ms; confirmed passing on dev hardware | Confirmed (01-03) |
| prefix="/auth" set in include_router (not in APIRouter) | Router reusable; prefix is a deployment detail | Confirmed (02-03) |
| Redis sliding-window rate limiting | Prevents boundary-burst attacks; Lua script atomicity needed | TBD Implementation |
| TOTP with constant-time comparison | Prevents timing attacks; uses `hmac.compare_digest(str(is_valid), str(True))` | Confirmed (02-02) |
| Two-step login pattern | Temporal separation reduces session hijack window; session token deleted on TOTP success | Confirmed (02-02) |
| TOTP replay key set before JWT issuance | Prevents retry-with-same-code even if token issuance fails (Pitfall 6) | Confirmed (02-02) |
| qrcode[pil] added as dependency | Required for QR code PNG generation in register_user; not in original pyproject.toml | Confirmed (02-02) |
| email-validator added as pydantic[email] extra | Required for EmailStr in auth schemas; declared in pyproject.toml | Confirmed (02-01) |

### Key Constraints

- **No Phase 1 auth logic:** All hashing, verification, tokens deferred to Phase 2
- **Closed-scope v1:** Only INFRA, AUTH, RATE requirements in roadmap; v2 features (backup codes, progressive lockout, etc.) deferred
- **Tech stack locked:** FastAPI + SQLite + Redis + argon2-cffi + PyOTP + PyJWT (no changes)
- **Demo target:** Local or university server; HTTPS optional for demo phase

### Risks & Mitigations

| Risk | Severity | Mitigation |
|------|----------|-----------|
| Timing attacks on TOTP | HIGH | Use `hmac.compare_digest()` for all comparisons; Phase 2 must enforce |
| Argon2id misconfiguration | HIGH | Benchmark on startup; Phase 1 non-negotiable |
| SQLite concurrency | MEDIUM | Enable WAL mode in Phase 1; test concurrent writes in Phase 2 |
| Rate limit bypass via X-Forwarded-For | MEDIUM | Validate against TRUSTED_PROXIES env var; Phase 3 requirement |
| Session fixation in two-step login | MEDIUM | 256-bit random token, single-use, 5 min TTL, immediate deletion after TOTP |

### Research Flags for Phase Planning

**Phase 2 Research Needs:**
- PyOTP QR code generation and integration testing with real authenticator apps
- Postman test suite design for two-step login flow

**Phase 3 Research Needs:**
- Lua script atomicity for Redis sliding-window sorted sets under concurrent load
- Load testing harness and pass criteria for rate limiting validation

---

## Session Continuity

Last session: 2026-05-11 (02-03 executed)
Stopped at: Phase 2 plan 02-03 complete — auth router (router.py) created with all 6 routes and mounted in main.py at /auth prefix.
Resume file: .planning/phases/02-core-authentication/02-03-SUMMARY.md

### Team Context

This is a 5-person university group project:
- Maksim Verevkin (U224N0219)
- Ivan Sukhanov (U231N0121) — GSD roadmapper
- Konstantinos Trimikliniotis (U234N0107)
- Dmitrii Agafonov (U234N0382)
- Ariana Mukhametova (U234N2836)

**Deliverable:** Working demo + presentation to professor demonstrating security features (rate limiting, Argon2id, TOTP, JWT).

### Next Steps

1. ~~Run `/gsd-plan-phase 1` to create Phase 1 plans~~ ✓ Done (3 plans, verified)
2. ~~Run `/gsd-execute-phase 1` plan 01-01~~ ✓ Done — pyproject.toml, directory skeleton, Settings singleton
3. ~~Execute 01-02~~ ✓ Done — SQLAlchemy engine (WAL mode), User model, Alembic + migration, auth.db created
4. ~~Execute 01-03~~ ✓ Done — FastAPI lifespan, Argon2 benchmark, Redis init, DI, /health endpoint
5. ~~Run `/gsd-plan-phase 2`~~ ✓ Done — 4 plans, 3 waves, verified (2026-05-11)
6. ~~Run `/gsd-execute-phase 2` plan 02-01~~ ✓ Done — JWT config fields in Settings, all 10 Pydantic auth schemas
7. ~~Run `/gsd-execute-phase 2` plan 02-02~~ ✓ Done — auth service layer (service.py) + JWT bearer dependency (dependencies.py)
8. ~~Run `/gsd-execute-phase 2` plan 02-03~~ ✓ Done — auth router (router.py) with 6 routes + mounted in main.py at /auth prefix
9. **Run `/gsd-execute-phase 2` plan 02-04** — qrcode dependency install + end-to-end verification of all 10 AUTH requirements
10. After Phase 2 completion, run `/gsd-plan-phase 3` for rate limiting

### Known Blockers

None currently. Roadmap is complete and ready for phase planning.

---

## Context Archive

**Roadmap created:** 2026-05-10
- Requirements analysis: 20 v1 requirements parsed
- Phase grouping: 3 natural boundaries identified (INFRA, AUTH, RATE)
- Coverage validation: 100% mapping (20/20)
- Research integration: Aligned with research suggestions from SUMMARY.md

**Next milestone:** Phase 1 plan creation and execution
