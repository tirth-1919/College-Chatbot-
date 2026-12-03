# Deployment and rollback procedure

**Purpose:** Operator checklist for a future approved release of AI FAQ Chat Bot.  
**Current state:** Preparation only. This document does not authorize deployment, production database access, migrations, or provider changes. Production readiness is not established.

## Release preparation

1. **Review the release.** Select a reviewed commit/artifact, inspect its full diff, and record the release owner and rollback owner. Do not release the current uncommitted worktree as an artifact.
2. **Validate the target environment.** The release pipeline must prove it is targeting the intended staging environment before any connection. Keep development, staging, and production credentials separate and managed outside source control. Never print secrets in job logs.
3. **Run release checks in staging.** Run backend unit/integration/RLS tests, both frontend type checks and production builds, portal end-to-end checks, provider smoke tests, crawler/PDF checks, and health/readiness checks using staging-only accounts and data.
4. **Review data prerequisites.** Obtain authorized AIT/RCTI catalogue and fee records and approved image/event records. Confirm institution administrators reviewed them. Never promote pending records or the Phase 18 source-review draft automatically.
5. **Review database changes.** Have the database owner review every migration and its lock, data, compatibility, backup, and rollback implications. Verify a recent backup and restoration procedure in a non-production environment. Apply migrations only through the approved migration pipeline; do not disable RLS or grant `BYPASSRLS`.
6. **Check storage and workers.** Confirm remote private storage permissions, bucket paths, Redis, crawler/document queues, worker heartbeats, and recovery behavior in staging. Confirm uploaded objects and database rows are tenant-scoped.
7. **Prepare observability.** Confirm health endpoints, error reporting, provider health, queue monitoring, rate limits, and dashboards are available. Agree on release-specific abort thresholds before deployment.

## Deployment sequence

1. Announce the approved release window and pause unrelated schema/configuration changes.
2. Take and verify the required backup/snapshot. Record its identifier in the release record without including credentials.
3. Apply only the migrations approved for this release through the deployment pipeline, then verify schema version, required indexes/extensions, RLS enablement, grants, and tenant policies.
4. Deploy the immutable backend artifact and compatible worker artifact. Wait for health and readiness; confirm database, Redis, storage, and workers are healthy.
5. Deploy the immutable user and admin frontend artifacts. Confirm expected assets load and both portals reach the intended backend.
6. Run the approved smoke suite: public health, authentication, student chat/history, college-scoped course/fee retrieval, admin review screens, provider failover, document processing, and crawler jobs. Use only approved staging data.
7. Monitor errors, latency, provider failures, queue depth, storage errors, and tenant authorization telemetry. Enable student traffic only after the release owner accepts the evidence.

## Rollback sequence

1. The release owner invokes the pre-agreed abort criteria and records the observed failure, timestamp, and artifact versions.
2. Stop further rollout. If background jobs could produce inconsistent data, pause the affected worker queues through the approved operations channel and preserve queued work for inspection.
3. Roll back backend, worker, and frontend artifacts to the last known-good immutable versions using the deployment platform. Restore the prior non-secret environment configuration from the approved secret/configuration manager if it changed.
4. Keep the database at the expanded schema when the prior application version remains compatible. Do not run an unreviewed destructive/down migration as an application rollback.
5. If data/schema rollback is required, have the database owner follow the separately verified backup restoration or forward-repair plan. Confirm RLS, grants, indexes, and tenant isolation after recovery.
6. Verify health/readiness, authentication, chat history ownership, tenant-scoped retrieval, and document/crawler queues. Keep the release blocked until the cause is understood and corrected.
7. Record the rollback, affected versions, backup reference, data impact, and follow-up owner. Notify stakeholders through the approved release process.

## Current Phase 18 gate result

- No production deployment or production database connection was performed.
- The isolated local database and Redis were used for local tests only.
- Remote production storage, production workers, provider credentials, and production migration state were not validated.
- The AIT/RCTI source-review catalogue remains pending administrator review and must not be loaded as verified chatbot data.
