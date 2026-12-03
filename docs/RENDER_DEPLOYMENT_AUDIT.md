# Zero-Cost Render Deployment Audit

**Status: BLOCKED - NOT DEPLOYED.**

Audit date: 2026-12-03

## Architecture

| Component | Planned hosting | Plan | Status |
|---|---|---|---|
| User frontend | Render Static Site | Free | NOT DEPLOYED |
| Admin frontend | Render Static Site | Free | NOT DEPLOYED |
| FastAPI backend | Render Docker Web Service | Free | NOT DEPLOYED |
| PostgreSQL | Existing Supabase project | Existing/unknown | NOT VERIFIED |
| Permanent files | Existing Supabase Storage | Existing/unknown | NOT VERIFIED |

No Render PostgreSQL, Redis, worker, Celery Beat, paid autoscaling, or paid resource is defined.

The Blueprint is [render.yaml](../render.yaml). It contains one free Docker API service and two static sites. Automatic deploy is disabled.

## Repository and safety

- Existing modified work was preserved.
- No commit, push, reset, force-push, production migration, database operation, Storage operation, or resource creation was performed.
- `.env` files remain excluded from source control.
- Render credentials and account access are unavailable.
- Supabase project credentials and live project identity are unavailable.
- The GitHub/Render integration and existing resource names cannot be verified.

## Frontend verification

Both Next.js applications support an export build using `NEXT_OUTPUT=export`.

| Check | User | Admin |
|---|---|---|
| Static export build | PASS | PASS |
| Deep route HTML output | PASS | PASS |
| Browser deep-route refresh | PASS | PASS |
| Standalone build | NOT RERUN / NOT VERIFIED | NOT RERUN / NOT VERIFIED |
| Frontend tests | No test script/files found | PASS - 21 tests |
| Fresh npm audit | PASS - zero known advisories | PASS - zero known advisories |

Dependency updates: both apps now use Next.js 15.5.29 and PostCSS 8.5.34, with PostCSS overridden to the safe direct version throughout the dependency trees. The admin test toolchain now uses Vitest 4.1.12 and Vite 6.4.6. Fresh `npm audit` checks returned zero vulnerabilities for both apps, including production-only audits. This is an audit snapshot, not a guarantee against future advisories.

Static export now fails the build if the HTTPS API URL or the other frontend's HTTPS origin is missing/invalid, instead of embedding localhost defaults. The tested bundles contain the supplied public API and cross-frontend URLs and no localhost API fallback. Browser checks verified direct refresh on the user's registration-status route and admin invitation route. They do not verify API connectivity or authenticated flows.

Source inspection found no middleware, route handlers, server actions, dynamic server APIs, or `next/image` usage that prevented static export. Authentication remains cookie-based and is not weakened for static hosting.

## Backend and workerless mode

The backend Dockerfile starts one Uvicorn worker and binds to Render's `PORT`.

Workerless mode is enabled in [render.yaml](../render.yaml) with `CELERY_WORKERS_ENABLED=false`.

- Supported lightweight chat behavior that is not dependent on Celery remains available.
- Optional Celery summary/evaluation jobs are skipped.
- PDF upload/retry, OCR/document processing, crawling, knowledge indexing, embeddings, and Celery schedules are explicitly unsupported until a real worker and scheduler are provided.
- Critical task dispatch does not silently fall back to in-memory processing.
- Job state persistence through Supabase requires an implementation and migration that do not currently exist; no generic durable job table is claimed.

Redis is not created or operated by the Blueprint. Despite workerless mode, this backend currently requires Redis: production configuration requires authenticated TLS `REDIS_URL` and `CELERY_BROKER_URL`; the rate limiter uses the broker URL; and readiness always probes `REDIS_URL`. Without those endpoints, rate-limited auth routes fail closed and readiness remains 503. No genuinely free Redis provider has been verified, so backend deployment remains BLOCKED unless a zero-cost TLS endpoint is confirmed. Workerless mode must not be described as Celery operational.

## Supabase and security

The backend production configuration requires:

- A hosted Supabase PostgreSQL URL using `college_app_user`.
- Matching Supabase database and Storage project identifiers.
- An application role with least privilege.
- A `SUPABASE_SERVICE_ROLE_KEY` kept only on the backend.
- A strong JWT secret and RLS context secret.
- Exact HTTPS CORS origins for the two frontends.
- Matching `USER_FRONTEND_URL` and `ADMIN_FRONTEND_URL` values.

No hosted database connection, RLS policy, college isolation behavior, Storage bucket, upload/download behavior, or migration state was verified. No production migration should run without explicit approval.

Manual read-only Supabase checklist:

1. Confirm the project reference in the Supabase dashboard matches the hostname in `SUPABASE_URL` and `DATABASE_APP_ROLE_URL`.
2. Verify `college_app_user` is the configured application role, is not a superuser, and has only required application privileges. Never paste credentials into chat or logs.
3. Inspect enabled/forced RLS and policies on tenant-owned tables. Confirm access is scoped to the authenticated college and cross-college reads/writes are denied.
4. Confirm the configured document bucket exists, is private, and its policies restrict object access by college/tenant. Verify object paths and signed URL policies without uploading, changing, or deleting data.
5. Inspect the migration ledger and compare it with the expected schema using read-only queries. Do not execute migrations or CRUD tests.
6. Confirm the two exact HTTPS frontend origins and verify they match `BACKEND_CORS_ORIGINS`, `USER_FRONTEND_URL`, and `ADMIN_FRONTEND_URL`.

## Email and notifications

Registration, additional-information, approval, invitation, and onboarding email links now use configured user/admin frontend origins instead of localhost. Focused tests cover those links and token/privacy behavior.

SMTP delivery is not guaranteed on free hosting and has not been live-tested. Outbound delivery requires a working SMTP provider and Render-compliant network access. Missing transport configuration is recorded as FAILED rather than simulated.

## Cost protection

The Blueprint defines no paid service.

Actual monthly cost remains `NOT VERIFIED` because:

- Render account plan, workspace usage, static-site limits, and overage controls cannot be inspected.
- Supabase plan, pause/usage limits, bandwidth, and backups cannot be inspected.
- Any future Redis or worker would require separate verification as genuinely free.
- AI provider usage may incur third-party charges.
- SMTP usage may incur third-party charges.

The source-defined topology is $0 for the specified Render/Supabase resources only when account limits are confirmed.

## Verification status

| Check | Result |
|---|---|
| Static export user frontend | PASS |
| Static export admin frontend | PASS |
| Admin frontend tests | PASS - 21 tests |
| User frontend test suite | NOT AVAILABLE - no test script/files |
| User/admin npm audits | PASS - zero known vulnerabilities |
| User/admin package-lock consistency check | PASS - `npm install --package-lock-only` |
| User/admin clean `npm ci` | BLOCKED - Windows/OneDrive denied removal of locked Next SWC binaries; dependencies were restored with `npm install` |
| Browser deep-route direct refresh | PASS for tested static routes |
| Static export URL guard | PASS - rejects missing URLs |
| Public API/CORS connection | NOT VERIFIED - no live backend URL |
| Render YAML topology | PASS |
| Backend notification/config targeted tests | PASS - 64 tests |
| Backend cookie/CSRF and access-log tests | PASS - 4 tests with pytest logging capture disabled |
| Backend full suite | 489 passed, 13 failed |
| Backend isolated PostgreSQL integration tests | BLOCKED - local test DB refused connections; production was not accessed |
| User/admin live URLs | BLOCKED |
| Backend live URL and health | BLOCKED |
| Supabase PostgreSQL | NOT VERIFIED |
| Supabase Storage | NOT VERIFIED |
| RLS and college isolation integration | NOT VERIFIED - local database unavailable |
| Registration/login live flow | NOT VERIFIED |
| Chat live flow | NOT VERIFIED |
| PDF and background processing | BLOCKED without worker |
| Fresh frontend dependency audits | PASS - zero known advisories |
| Actual monthly cost | NOT VERIFIED |

The 13 backend-suite failures were 10 database-backed integration cases (connection refused on the isolated local test database) and three TestClient cases affected by this environment's `httpx2` logging-format incompatibility. The latter four cookie/access-log tests pass when pytest's logging-capture plugin is disabled. The full run also emitted a pre-existing unawaited document-processing coroutine warning; no production database was contacted.

## Remaining manual actions

1. Review and approve the dirty worktree and any desired commit/push.
2. Confirm the exact Render account plan and zero-cost/overage settings.
3. Confirm the existing Supabase project identity, app role, RLS, bucket, migration state, and storage policies.
4. Supply `NEXT_PUBLIC_API_URL` ending in `/api/v1` plus `NEXT_PUBLIC_ADMIN_URL` for the user static site; supply the API URL plus `NEXT_PUBLIC_USER_URL` for the admin site. All must be public HTTPS values.
5. Set backend `USER_FRONTEND_URL`, `ADMIN_FRONTEND_URL`, and `BACKEND_CORS_ORIGINS` to exactly the same two HTTPS origins. Configure Supabase keys, restricted database role, strong JWT/RLS secrets, and AI provider values only in backend secrets.
6. Confirm and configure a genuinely free TLS Redis endpoint for both required Redis settings, or stop: auth rate limiting and API readiness depend on it. Do not add a paid Redis, worker, or scheduler.
7. Configure a working notification transport if email is required; SMTP is not live-verified and may be restricted on Render Free.
8. Review the uncommitted worktree selectively, then deploy and verify live URLs only after all blockers are resolved.
