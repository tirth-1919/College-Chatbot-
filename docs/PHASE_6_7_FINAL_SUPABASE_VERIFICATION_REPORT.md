# Phase 6.7 — Final Supabase Verification and Data Reconciliation

**Overall status: FAIL / NOT VERIFIED. Do not claim 100% Supabase-only completion.**

The codebase routes the production application database and permanent-file operations toward Supabase, and isolated tests verify substantial RLS behavior. However, actual Render and hosted Supabase configuration could not be inspected with approved read-only credentials. The local PDF cannot be matched to a live Storage object. Sensitive SQL/JSON snapshots remain in `backups/`; no complete, verified restore bundle was found. The isolated PostgreSQL test database is missing a modelled table/migration. Redis/Celery and scheduler state use non-Supabase infrastructure, and external-provider retention is unknown.

No hosted database or Storage connection was made. No production CRUD, upload, deletion, migration, settings change, backup restore, or deployment was performed. No backup, PDF, Docker container, or Docker volume was deleted.

## 1. Executive summary

| Area | Result | Finding |
|---|---|---|
| Live production database target | **NOT VERIFIED** | The Render CLI/API credential is not available in this environment. Render source configuration declares the required variables, but actual values/project identifiers are inaccessible. |
| Live Storage project and bucket | **NOT VERIFIED** | No approved read-only Supabase credential/tool is available. The bucket name is declared in source; project match and object contents are not confirmed. |
| Local PDF reconciliation | **PARTIAL** | Local size and SHA-256 are verified below. Hosted path, presence, size, and hash remain unknown. |
| Local backups | **FAIL** | Seven SQL/JSON files exist locally. Six contain data exports with sensitive data categories; none has a verified restore alternative. |
| Redis/Celery | **PARTIAL / NOT VERIFIED** | Redis uses temporary cache/rate-limit/heartbeat state and Celery queues/results. Production Redis durability and queue recovery were not tested. Business rows are written to PostgreSQL, but queued work may be delayed or stranded if Redis state is lost. |
| RLS and migrations | **PARTIAL / FAIL** | Isolated tests passed and the runtime role is `NOBYPASSRLS`. The isolated database has RLS on all 37 present app tables, but the model registry expects 38; `unanswered_question_occurrences` is absent and no migration ledger was found. Production policy state is unknown. |
| External services | **NOT VERIFIED** | AI, SMTP, Sentry (if configured), Render logs, and Render Key Value may receive or retain application data. Provider-side retention policies/settings were not available. |
| Local test results | **PASS with qualifications** | Backend, targeted RLS, frontend typecheck/tests, and Compose checks passed as detailed in Section 8. Hosted behavior and Redis restart/restore tests remain unverified. |

## 2. Production database verification

### Read-only access outcome

- **Render live service configuration: NOT VERIFIED.** No Render CLI or `RENDER_API_KEY` was available in the process environment.
- **Hosted database target/project ID: NOT VERIFIED.** No hosted `DATABASE_APP_ROLE_URL` was available in the process environment; no `.env` credential was read or used for a connection.
- **Production environment mode: NOT VERIFIED live.** The checked-in [`render.yaml`](../render.yaml) declares `ENVIRONMENT=production`; that is desired configuration, not proof of the active Render service setting.
- **Production database and Storage project identifiers/match: NOT VERIFIED.** Production code requires hosted Supabase PostgreSQL, a Storage URL on the same Supabase project, and a configured bucket. The actual secret values were unavailable.
- **Render worker and Beat: PARTIAL.** The source manifest declares one worker and one Beat service. The worker runs Celery with concurrency 4; Beat writes its schedule to `/tmp/celerybeat-schedule`. Whether these definitions match the active services is not verified.
- The production config guard and its tests are source/local evidence only. They do not prove the live service uses valid values or that the app is deployed with this code.

Evidence: [`backend/app/core/config.py`](../backend/app/core/config.py), [`backend/app/database/connection.py`](../backend/app/database/connection.py), and [`render.yaml`](../render.yaml).

## 3. Local PDF checksum reconciliation

| Local artifact | Size | Local SHA-256 | Hosted Storage result |
|---|---:|---|---|
| `storage/college-documents/11111111-1111-1111-1111-111111111111/e27c1094-142f-4f69-860a-98d192cdcfe1.pdf` | 2,858 bytes | `CCC65520B1349073694397EAD9E0DFCC8B3163036DE192CFA919307FBA0BECC1` | **NOT VERIFIED:** no approved read-only Storage credential was available; no list/download was attempted. Exact hosted object path, existence, size, and SHA-256 are unknown. |

The previous local inventory reports a database record and bucket object with the same reported size, but explicitly did not compare the cloud checksum or verify the exact object path. Treat the filename-derived object key as a candidate only; it is not confirmed evidence. Preserve the local original. No upload or deletion occurred.

Evidence: [`docs/LOCAL_STORAGE_MIGRATION_REPORT.md`](./LOCAL_STORAGE_MIGRATION_REPORT.md), [`backend/app/services/storage_service.py`](../backend/app/services/storage_service.py).

## 4. Local database snapshot inventory and recovery

File sizes and timestamps below are from the current local filesystem. Sensitive classification is based on schema/JSON field-name inspection only; no record values were printed. Data snapshots expose identity/contact, authentication-related, institutional, or conversation-content categories and must be treated as sensitive. No repository-level encryption or restore validation was established.

| File | Size | Created / modified (local time, +05:30) | Safely identifiable contents | Sensitive? | Verified alternative / restore |
|---|---:|---|---|---|---|
| `supabase_pre_002_failover_columns_20261117_110705Z.sql` | 97,023 B | 2026-11-17 16:37:21 / 16:37:21 | Data-only SQL `INSERT`s for identity/tenant, onboarding, chat, documents, crawling/web, AI-provider, and audit tables. No `CREATE TABLE` statements. | **Yes** | Other snapshots exist, but none is a verified/restored alternative. |
| `supabase_pre_025_041_20261202.json` | 969,137 B | 2026-12-02 13:40:34 / 13:40:34 | JSON arrays for 31 relational categories, including identity, academic catalogue, documents/knowledge, chat, feedback/support, crawling, notifications, AI, and audit. | **Yes** | No verified/restored alternative. |
| `supabase_pre_remediation_20261116_163815Z.sql` | 93,496 B | 2026-11-16 22:08:28 / 22:08:28 | Data-only SQL `INSERT`s for identity/tenant, onboarding, chat, documents, crawling/web, AI-provider, and audit tables. No `CREATE TABLE` statements. | **Yes** | Other snapshots exist, but none is a verified/restored alternative. |
| `supabase_pre_remediation_20261116_163815Z_data.json` | 99,074 B | 2026-11-16 22:08:28 / 22:08:28 | JSON export with metadata and data for identity, tenant/onboarding, chat, documents/knowledge, feedback/support, crawling, AI, and audit categories. | **Yes** | No verified/restored alternative. |
| `supabase_schema_ddl_20261116_164201Z.sql` | 7,806 B | 2026-11-16 22:12:02 / 22:12:02 | Schema/policy artifact: 3 function and 34 policy definitions; no row data and no table DDL. It is not a standalone database backup. | **No personal row data detected; schema details are sensitive operational information.** | Not a restorable alternative by itself. |
| `supabase_stage2_pre_execution_20261116_173124Z.sql` | 93,591 B | 2026-11-16 23:01:38 / 23:01:38 | Data-only SQL `INSERT`s for identity/tenant, onboarding, chat, documents, crawling/web, AI-provider, and audit tables. No `CREATE TABLE` statements. | **Yes** | Other snapshots exist, but none is a verified/restored alternative. |
| `supabase_stage2_pre_execution_20261116_173124Z_data.json` | 95,148 B | 2026-11-16 23:01:38 / 23:01:38 | JSON arrays for 27 relational categories, including identity, tenant/onboarding, documents/knowledge, chat, feedback/support, crawling, notifications, AI, and audit. | **Yes** | No verified/restored alternative. |

### Restore result and recommended backup controls

- **Restore test: BLOCKED / NOT RUN.** The SQL files inspected are data-only exports; the DDL file has functions/policies but no table definitions. JSON files require a documented compatible importer. The current isolated test database is not a clean, complete restore target and is missing a modelled table. No complete self-contained backup plus matching schema/restore procedure was identified. A restore was not attempted rather than creating another uncontrolled copy of sensitive data.
- Multiple dated files are present, but **none is a verified alternative backup** until its integrity and restoreability have been tested.
- Recommended: place encrypted backup artifacts in a private, access-restricted backup location (for example a dedicated private Supabase Storage backup bucket, separate from user documents), use client-side authenticated encryption with keys managed outside the application, enforce least-privilege access and audit logging, and define retention with the data owner (suggested starting point: 30 daily, 12 monthly, subject to legal/compliance approval).
- Document a repeatable export manifest with schema version, project/environment identifier, table/object inventory, checksums, and encrypted key-rotation procedure. Rehearse restores in a separately isolated project/database, verify row counts and RLS, then retain evidence. Do not upload or retire any current file without separate approval.

## 5. Redis and Celery durability

### Redis key/state classification

| Data structure | Purpose / classification | Durability and business impact |
|---|---|---|
| `rate-limit:{digest}:window`, `:block`, `:violations` sorted sets/keys | Rate-limit state and temporary abuse blocks. The digest is derived from client IP and route; entries use short expirations (window and abuse/block state are on the order of minutes). | Operational, temporary. Loss resets rate-limit counters/blocks; it does not delete database rows. |
| `chat:starter-questions:v1:{college}:{language}` string | Cache of derived starter questions; 300-second TTL. Source questions are queried from PostgreSQL knowledge chunks. | Recomputable cache; loss falls back to PostgreSQL. |
| Celery broker queues and task messages | Queue state for document, crawl, summary, reporting, and related jobs. Messages contain task arguments/identifiers; actual task payloads vary by task. | Operational but important for work completion. Losing queued messages does not remove already committed PostgreSQL records, but can delay/strand jobs and leave persisted job records awaiting processing. |
| Celery result-backend keys | Task result/status state; `CELERY_RESULT_BACKEND` points at Redis. No application `AsyncResult`/result lookup usage was found in the inspected code. | Not a canonical business-data store. Production retention/expiry behavior is not configured or verified here. |
| `college_chatbot:workers:heartbeat:*`, `college_chatbot:beat:heartbeat` | Heartbeat keys with a 12-second TTL. `college_chatbot:workers:active` is a Redis set of worker IDs, cleaned on normal shutdown; stale members can remain after an abrupt loss, but health checks ignore expired heartbeat keys. | Temporary health/operational state. |
| Redis locks | No separate application-level lock key/lock implementation was found in the inspected Redis consumers. Celery internals may still use broker coordination structures. | No independent app lock state established by source inspection. |

### Recovery/idempotency assessment

- Local Compose disables Redis RDB/AOF and has no Redis data volume. [`render.yaml`](../render.yaml) configures a separate Render Key Value service for broker/cache/result use; its actual persistence/eviction/restart behavior is **NOT VERIFIED**.
- PostgreSQL contains the durable domain rows (documents, crawl jobs, chat sessions, etc.). Selected task handlers update those rows, retry failures, and several task types use `acks_late=True`/`reject_on_worker_lost=True`.
- Delivery semantics are not uniform: document/crawler dispatch paths have retry/fallback behavior but do not declare the same late-ack settings as every other task. No complete transactional outbox or universal database-to-queue reconciliation was found. Therefore, not every task is proven idempotent or guaranteed to be requeued after Redis loss.
- **Can Redis loss permanently destroy committed business records?** No such deletion path was found; committed relational records are in PostgreSQL. **Can loss leave business processing incomplete? Yes, potentially:** queued tasks, result status, or scheduler timing may be lost, and automatic recovery is not proven for every task.
- Beat writes a schedule file to a Compose named volume or Render `/tmp/celerybeat-schedule`; it is not stored in PostgreSQL. The deployment's actual filesystem durability and restart/duplicate scheduling behavior are **NOT VERIFIED**.
- Redis restart/task-recovery test: **NOT RUN.** The available test Redis is a shared local service, not a separately disposable broker; it was not restarted and production Redis was not contacted.

Evidence: [`backend/app/middleware/rate_limit.py`](../backend/app/middleware/rate_limit.py), [`backend/app/services/starter_question_service.py`](../backend/app/services/starter_question_service.py), [`backend/app/tasks/worker_health.py`](../backend/app/tasks/worker_health.py), [`backend/app/tasks/celery_app.py`](../backend/app/tasks/celery_app.py), [`backend/app/tasks/document_tasks.py`](../backend/app/tasks/document_tasks.py), [`backend/app/tasks/crawler_tasks.py`](../backend/app/tasks/crawler_tasks.py), [`docker-compose.yml`](../docker-compose.yml), [`docker-compose.prod.yml`](../docker-compose.prod.yml), and [`render.yaml`](../render.yaml).

## 6. RLS and migration verification

### Isolated PostgreSQL inspection

Read-only catalog queries used only the guarded local test target (`127.0.0.1:54322`, mapped to the test PostgreSQL container). No production target was used.

- SQLAlchemy model registry: **38** expected application tables.
- Isolated database: **37** matching model tables present; **`unanswered_question_occurrences` is missing**. The source migration [`database/migrations/033_unanswered_question_occurrences.sql`](../database/migrations/033_unanswered_question_occurrences.sql) creates it and enables/forces RLS.
- All **37 present model tables** had RLS enabled and at least one policy. Public schema totals: 37 tables with RLS enabled, 13 with `FORCE ROW LEVEL SECURITY`, 68 policies. This does not prove that the absent table's policy/grants are deployed.
- No migration-version/ledger table was found in the inspected local database. Therefore, **all expected migrations applied: NOT VERIFIED**; the missing table is affirmative evidence that this test database is not at the complete model schema.
- Isolated runtime role `college_app_user`: `SUPERUSER=false`, `BYPASSRLS=false`, `CREATEROLE=false`, `CREATEDB=false`, `REPLICATION=false`, no role memberships. It has `USAGE` but not `CREATE` on `public`, cannot create databases, and can create temporary tables.
- The role has table grants across the existing schema (37 `SELECT`, 37 `INSERT`, 36 `UPDATE`, 35 `DELETE` grants). RLS is the row isolation boundary. **Least privilege: PARTIAL**—global elevated attributes are absent, but the breadth/necessity of per-table DML grants was not fully adjudicated.

### Isolated RLS tests

- The selected authorization/RLS suite passed **24 tests** against the isolated test environment. It covers tenant-scoped reviews, answer quality, saved answers, summaries, super-admin-only settings, and route/context authorization including cross-college admin denial.
- Full backend regression also passed after disabling the incompatible `httpx2` logger (Section 8).
- **Role matrix remains PARTIAL:** source policies and tests provide evidence for college-admin tenant checks and super-admin settings. There is not a complete live-PostgreSQL CRUD matrix for every table and each Student, College Admin, and Super Admin role. The missing `unanswered_question_occurrences` table was not validated by that database.
- **Production RLS/grants: NOT VERIFIED.** No hosted query was run.
- **Production migrations:** the current production synchronous engine uses the application-role URL; a separate privileged migration workflow/credential is not established by this inspection. Schema migration requires an explicitly controlled operator process that does not broaden the runtime role.

## 7. External service data retention

| Service | Data the application may send/store | Retention result |
|---|---|---|
| Google Gemini | User prompt, system instruction, retrieved institutional evidence, and document/website text sent for embeddings. | Provider account settings/terms were not inspected: **NOT VERIFIED**. |
| OpenAI / xKiro code paths | Source contains OpenAI-compatible chat-completion code that sends prompt and retrieved evidence. Activation/configuration is not established from the Render manifest; live keys/config were not inspected. | **NOT VERIFIED**; do not infer active usage or zero retention. |
| SMTP relay | Recipient email, subject/body, optional attachments; invitation email content includes a one-time invitation link. Notification audit records are also written to PostgreSQL, with some sensitive invitation content intentionally omitted from the audit version. | SMTP relay retention/logging policy not inspected: **NOT VERIFIED**. |
| Sentry | Optional errors/traces. Source uses `send_default_pii=False` and a scrubber for selected headers/body fields and user identity fields, but it does not establish that all prompt/message/query data is removed if captured. `SENTRY_DSN` is optional and its live value is unknown. | Activation and Sentry project retention settings **NOT VERIFIED**; cannot claim zero user-inquiry transmission. |
| Render logs / container logs | Access log prints client IP, full URL including query string, status, latency, and request ID. Query parameters may contain tracking codes or other sensitive values. Compose production logs rotate locally; Render provider log retention was not inspected. | **NOT VERIFIED**. |
| Render Key Value (Redis) | Rate-limit state, task messages/results, and health keys as described above. | Provider persistence/retention is **NOT VERIFIED**. |

Evidence: [`backend/app/services/ai_provider_service.py`](../backend/app/services/ai_provider_service.py), [`backend/app/services/embedding_service.py`](../backend/app/services/embedding_service.py), [`backend/app/services/notification_service.py`](../backend/app/services/notification_service.py), [`backend/app/services/email_transport.py`](../backend/app/services/email_transport.py), [`backend/app/core/sentry.py`](../backend/app/core/sentry.py), and [`backend/app/middleware/access_log_middleware.py`](../backend/app/middleware/access_log_middleware.py).

## 8. Tests and evidence classification

| Check | Result | Evidence class / qualification |
|---|---|---|
| `python -m pytest -q backend/tests --log-disable=httpx2` | **494 passed, 2 warnings** | Local isolated regression. The logger was disabled because the installed `httpx2` emits a `%d` formatting error for a string status code in test logging; this does not change request assertions. Warnings include an existing deprecation and an un-awaited coroutine warning in a document-processing test. |
| Focused RLS/authorization tests | **24 passed** | Isolated PostgreSQL integration/unit tests; not production. |
| `python -m pytest -q backend/tests/test_config.py backend/tests/test_supabase_storage_only.py` | **42 passed** | Configuration tests plus mocked Storage tests; not a hosted Storage test. |
| User frontend `tsc --noEmit` | **Passed** | Local typecheck. |
| Admin frontend `tsc --noEmit` | **Passed** | Local typecheck. |
| Admin frontend `vitest run` | **21 passed across 4 files** | Local frontend tests; React/Vite deprecation and `act` warnings remain. |
| Compose config validation (development and production files) | **Passed** | Static config validation; existing obsolete `version` warning on production Compose. |
| Hosted Render/Supabase config and object verification | **NOT RUN** | No approved read-only production access available. |
| Backup restoration | **BLOCKED / NOT RUN** | No self-contained schema+data restore artifact and no verified restore process. |
| Redis restart/task recovery | **NOT RUN** | No independent disposable broker; no production Redis contact. |

## 9. Remaining blockers

1. Provide an approved, read-only Render configuration inspection path or have an operator confirm the active production mode, database and Storage project identifiers, bucket, and worker/Beat settings without sharing secret values.
2. Provide approved read-only Supabase Storage access or an operator-generated object metadata/checksum attestation for the exact PDF object. Local SHA-256 is available above.
3. Reconcile or quarantine the sensitive local snapshots under an approved retention policy; do not delete or upload them in this phase.
4. Resolve the isolated schema gap (`unanswered_question_occurrences`) through the approved migration process before claiming complete migration/RLS coverage. Do not apply it to production as part of this verification.
5. Establish a production-safe Redis durability/requeue/reconciliation policy and perform restart/recovery tests against a separately disposable broker.
6. Confirm vendor retention/log settings for AI, SMTP, Sentry, Render logs, and Render Key Value.

## 10. Actions requiring separate production approval

- Any Storage upload, overwrite, download using privileged credentials, or deletion of the local PDF/object.
- Any production database write, migration, CRUD validation, RLS/grant change, or backup restore.
- Any change to Render, Redis, SMTP, AI-provider, Sentry, or log-retention settings.
- Any upload, relocation, encryption transformation, or deletion of the local SQL/JSON backups.
- Any production deployment or application release.

The current phase performed only local filesystem metadata/hash reads, isolated PostgreSQL read-only catalog queries, isolated tests, and source/config inspection.

## 11. Final classification

**A. Permanent business data stored in Supabase:** Source code routes relational application records to PostgreSQL and permanent document/assets to Supabase Storage, but live production targets and full object reconciliation are **NOT VERIFIED**. Existing local PDF and snapshot copies remain, so strict completion is **FAIL**.

**B. Temporary operational state in Redis or browser memory/storage:** Rate limits, cache entries, worker health, Celery queues/results, scheduler state, UI preferences/context, tab-scoped session IDs, and anonymous visitor capabilities are outside PostgreSQL/Storage. They are intended as operational or UI state, but Render Redis durability and job recovery are **NOT VERIFIED**.

**C. Development files and protected backups:** Local development PostgreSQL/Redis and scheduler volumes are present by design. Seven backup/snapshot files and one PDF remain in the worktree. Data-bearing snapshots are sensitive; no file, volume, or container was removed.

**D. External services that may process application data:** Gemini and configured AI paths, SMTP, optional Sentry, Render logs, and Render Key Value may process or retain prompts, evidence, document text, email content, identifiers, network metadata, or task state. Their provider-side retention settings are **NOT VERIFIED**.
