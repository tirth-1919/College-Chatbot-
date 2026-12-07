# Phase 20.1/20.2 — Separate Worker Reliability Design

## Scope and current state

This is a local-only reliability change. No Render deployment, production
environment-variable change, production data change, production migration,
commit, or push was performed. The existing FastAPI + Celery architecture,
queue names, and registered task names are retained.

PostgreSQL is the source of truth. Redis carries Celery messages but is not the
only record of requested work. Migrations 045 and 046 add a tenant-owned outbox with
task arguments, queue, stable task ID, attempt count/timestamps, publication
state, error summary, and separate publisher/execution leases. Crawl and PDF
rows plus their initial dispatch records are committed before Redis publish;
PDF upload records the task intent in the document transaction. A dedicated
signed, non-super-admin worker capability can read and claim the outbox and
read the UUID-only reconciliation tenant registry. The application role has
`SELECT` only on the registry; DML privileges are revoked and the
security-definer college-insert trigger is its application write path.
Reconciliation then opens a separately signed tenant context for business rows; it does not receive
global document or crawl access. The registry trigger records new colleges,
and the worker backfills pending crawl/PDF rows per tenant to cover the crash
window between older business-row commits and outbox inserts.

The dispatcher claims rows atomically with `FOR UPDATE SKIP LOCKED`, publishes
with the outbox UUID as Celery task ID, and acknowledges only while it still
owns the outbox fencing token. A crash between publish and acknowledgement
causes safe redelivery after lease expiry. A duplicate outbox delivery is
rejected before task business logic. A published/running record that never
finishes is eligible for republish after its execution lease expires. Worker
startup reconciles immediately and a single guarded loop repeats every minute
while the worker is awake. API producers make up to three short reconciliation
attempts; failed publication remains `PENDING` rather than marking the business
record terminally failed.

Existing crawl/PDF job claims are tenant-scoped atomic updates using a random
fencing token per attempt. Every renewal, status, completion, failure and
release write requires the row ID, college ID, current token, and a lease that
is still live. Their 60-second lease renews every 20 seconds. Renewal loss
cancels async work and prevents durable success acknowledgement. PDF extraction
and OCR run in a worker thread so synchronous Tesseract work does not block the
async renewal loop. AIT/RCTI separation continues to rely on
`DATABASE_APP_ROLE_URL`, signed HMAC tenant context, and PostgreSQL RLS. No
service-role bypass is used for worker job processing or outbox access.

Document indexing checks and renews the current document lease in the same
transaction immediately before committing extracted facts and knowledge
chunks. A stale or replaced attempt therefore rolls back its staged indexing
writes. Outbox task retries move the execution row back to `PUBLISHED` under
the current execution token before Celery acknowledges the retry exception;
terminal failures are recorded as `FAILED`, and interrupted workers are
recovered after execution-lease expiry.

The worker UUID is not a database role or a human account. Ordinary HTTP users
cannot create the signed HMAC context. The database capability is limited to
outbox operations and the reconciliation tenant registry rather than platform
super-admin policies. The HMAC secret is shared by backend processes, however;
any compromised or misused process holding `RLS_CONTEXT_SECRET` could mint
this narrow capability. This is context-scoped authority, not cryptographic
proof that a request originated from the worker process. Keep migration 046 as
a production prerequisite and review the shared-secret boundary before
applying it; do not describe the principal as process-isolated.

PDF failures remain claimable through Celery retry attempts; `FAILED` is written
only on terminal failure. `attempt_count` counts successfully claimed task
attempts. Manual reprocessing creates a new dispatch record.

Durable crawl and knowledge-index tasks use late acknowledgement and reject
worker-loss messages. A worker-loss redelivery that arrives while the original
60-second PostgreSQL execution lease is still live is treated as a duplicate
and acknowledged without running business logic. If the worker actually died,
the outbox reconciler republishes the task after that execution lease expires;
immediate business-task redelivery is therefore not guaranteed. The current
execution token fences stale completion, and the recovery test exercises this
lease-expiry path without claiming a live-broker worker-kill test.

## Feature flags

| Variable | Meaning |
| --- | --- |
| `CELERY_WORKERS_ENABLED` | Legacy local-worker execution switch. `false` on the API; `true` on the worker service. It no longer gates whether API producers may publish. |
| `CELERY_PUBLISHING_ENABLED` | Enables API publication to the existing Celery broker. Keep `true` on API and worker services when background work is offered. |
| `SEPARATE_WORKER_ENABLED` | Declares that the separate worker service is expected and controls worker-specific health state. |
| `WORKER_WAKE_URL` / `WORKER_WAKE_SECRET` | Optional API-to-worker wake control plane. The secret is sent only as `X-Worker-Wakeup-Secret`; `/wake` accepts no task payload. |
| `WORKER_HTTP_PORT` | Local fallback only. Render's injected `PORT` takes precedence over this setting. Do not set a conflicting Render port. |
| `WORKER_SHUTDOWN_TIMEOUT_SECONDS` | Warm Celery child shutdown grace before the parent escalates to kill. |
| `WORKER_STARTUP_GRACE_SECONDS` | Maximum time for the newly spawned Celery child to publish its PID-qualified heartbeat before it is unhealthy. Defaults to 45 seconds; accepted range is 5–300 seconds. |

Keep `DATABASE_APP_ROLE_URL`, `RLS_CONTEXT_SECRET`, `CELERY_BROKER_URL`, and
`CELERY_RESULT_BACKEND` consistent across API and worker. The application role
must retain RLS enforcement. Do not substitute `SUPABASE_SERVICE_ROLE_KEY` for
database access.

## Render setup (instructions only; not applied)

`render.yaml` defines a single-instance worker Web Service running
`python -m app.worker_service`, with health path `/health`. Render's `PORT` is
used by the worker FastAPI listener and the Docker health check; local
development falls back to `WORKER_HTTP_PORT` (8001 in the examples) or 8000.
The API health path remains `/api/v1/health/ready`.

The worker health listener reads `WORKER_HTTP_HOST`. Direct local runs default
to loopback; the Docker image sets the container-network bind required for
Render health probes to reach `/health`.

The worker child subscribes to the default `celery` queue plus the routed
`crawlers` and `documents` queues. A registered task and a healthy Redis
heartbeat do not prove that the worker is consuming the queue to which a
producer published. The embedded Beat scheduler uses the explicit
`/app/celerybeat/celerybeat-schedule` path; the Docker image creates that
directory owned by `appuser`, instead of relying on the default schedule file
in the application working directory.

Configure the API service with `CELERY_WORKERS_ENABLED=false`,
`CELERY_PUBLISHING_ENABLED=true`, `SEPARATE_WORKER_ENABLED=true`, the shared
database-app-role/RLS/Redis settings, and the worker wake URL/secret. Configure
the worker with `CELERY_WORKERS_ENABLED=true`, `CELERY_PUBLISHING_ENABLED=true`,
`SEPARATE_WORKER_ENABLED=true`, `SERVICE_HEALTH_PATH=/health`, and the same
database-app-role/RLS/Redis settings and wake secret. Do not set
`WORKER_HTTP_PORT` on Render; use the injected `PORT`.

The API readiness endpoint reports separate-worker status but does not require
the worker heartbeat for API readiness. API readiness therefore is not proof
that the sleeping separate worker is healthy. The worker `/health` response reports `DISABLED`, `SLEEPING`, `STARTING`,
`CONNECTED`, `PROCESSING`, or `UNHEALTHY`, along with child-process and
non-secret heartbeat metadata. Startup is bounded by
`WORKER_STARTUP_GRACE_SECONDS`; a missing, expired, or non-matching child PID
heartbeat after that grace returns HTTP 503. With Redis reachable, the
supervisor terminates and restarts a still-running child with stale heartbeat
evidence. Redis unavailability also returns HTTP 503 but does not cause a
restart loop. An intentionally stopped child remains `SLEEPING`. `PROCESSING`
comes from expiring task execution evidence, not a constant.

All four Render services target `main` and specify
`autoDeployTrigger: "off"` in the local Blueprint. This disables Blueprint
automatic deployment; actual dashboard state was not inspected or changed.

## Free-tier limitations and excluded work

Render Free may sleep after inactivity, may restart, and has a shared monthly
instance-hour allowance. PostgreSQL keeps requests durable while the worker is
asleep, but **execution is not guaranteed while asleep**. Work can wait until
Render is awakened by a producer, a request reaches the service, and the broker
and database are available. There is no uptime-ping loop and no claim of
guaranteed completion or latency on the free tier.

The outbox covers crawl, PDF extraction/OCR, website/document embedding and
indexing, chat summaries, sampled answer-quality tasks, and scheduled website
crawl dispatch. The following periodic Beat jobs retain Celery Beat as their
schedule source and do not have durable per-task outbox records: inactive chat
session archival, weekly knowledge-gap reports, monthly college-health
reports, and verified FAQ drafting. A Beat or broker failure can therefore
skip a scheduled occurrence; these are not covered by the outbox recovery
guarantee.

Celery's soft time limit is 3,000 seconds and hard time limit is 3,600 seconds.
Individual Tesseract calls are bounded to 60 seconds, and blocking extraction
runs off the asyncio loop, but a PDF may contain up to 500 pages. Total
extraction/indexing time can still exceed the task limits. Such a task is
terminated/retried rather than guaranteed to finish; reducing page count or
introducing resumable page batches remains a separate product decision.

## Migration and rollback

Required order: `044_durable_worker_leases.sql`,
`045_durable_task_outbox.sql`, then `046_durable_worker_capability.sql`. This
repository change applies migrations only to the guarded disposable local test
database; no production migration was run. Migration 046 replaces worker
platform-super-admin outbox access with a signed, narrow capability and tenant
registry. It does not weaken existing business-table RLS policies or grant
service-role access. Review and apply all required migrations through the
normal database change process before deploying code that depends on them.

Rollback procedure after approval: stop the worker service and stop API
publication (`CELERY_PUBLISHING_ENABLED=false`) only after inspecting pending
outbox rows and crawl/document jobs; retain migrations 045 and 046 and their data until
pending tasks are drained or deliberately handled; roll back application code
through the reviewed change process. Do not drop the outbox table as part of an
application rollback. Migration rollback is a separate reviewed operation and
must not discard pending work.
