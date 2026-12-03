# Render deployment preparation

This repository contains a Render Blueprint in [`render.yaml`](../render.yaml) for the API, Celery worker, Celery Beat, student portal, admin portal, and a private Redis-compatible Key Value service. The Blueprint is intentionally configured with automatic deploys disabled. It has not been connected to Render or deployed.

## Before creating services

1. Review the Blueprint and Render plan costs. It uses paid compute plans for the API, worker, Beat, and Next.js services; Redis is provisioned without external IP access.
2. Create a non-production staging Supabase project and verify that it has `pgvector`, the project migrations required for the release, private document storage, and the least-privilege `college_app_user` role with `NOBYPASSRLS`.
3. Configure the database RLS-context key using the database-owner procedure associated with migration 021. The value in Render's `RLS_CONTEXT_SECRET` must be the same independent 32-byte hexadecimal secret provisioned in that staging database.
4. Link the repository to Render and review the Blueprint diff before creating or syncing any resource. Keep all automatic deploy triggers disabled until an operator explicitly approves a deployment.

## Render environment variables

The Blueprint uses an environment group for backend API and worker settings. Render will prompt for `sync: false` entries; enter them directly in Render's secret environment UI. Never put credentials in this repository, the Blueprint, a browser-visible variable, or build logs.

| Variable | Services | Required configuration |
| --- | --- | --- |
| `DATABASE_APP_ROLE_URL` | API, worker, Beat | Supabase PostgreSQL connection for `college_app_user`, with TLS and the connection mode validated for `asyncpg`. It must not be a postgres/owner/service-role connection. |
| `RLS_CONTEXT_SECRET` | API, worker, Beat | The 64-character hexadecimal RLS context secret matching the value provisioned in the database. Keep it independent from the JWT key. |
| `JWT_SECRET_KEY` | API, worker, Beat | Preserve the existing value when migrating an existing installation so current tokens are not invalidated. Store only in Render secrets. |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` | API, worker, Beat | Values from the intended Supabase project. Treat the service-role key as highly privileged and never expose it to either frontend. |
| `GEMINI_API_KEY` | API, worker, Beat | Google AI Studio key. Keep Gemini as the configured provider; do not enable or add another provider as part of this deployment preparation. |
| `ADMIN_FRONTEND_URL` | API, worker, Beat | The exact HTTPS origin of the admin portal, without a path, query, or trailing slash. The production settings validator rejects localhost and plain HTTP. |
| `BACKEND_CORS_ORIGINS` | API | A JSON array string containing the exact HTTPS origins of both student and admin portals, for example `["https://student.example.edu","https://admin.example.edu"]`. Do not include paths or wildcard origins. |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | API, worker, Beat | Supplied by the Blueprint from the same-region private Key Value connection. These values are not secrets in the Blueprint. |
| `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | API, worker, Beat | Optional delivery configuration. Set all required SMTP credentials in Render secrets before expecting email reports or alerts to arrive. SMTP acceptance is not proof of inbox delivery. |
| `NEXT_PUBLIC_API_URL` | Student and admin portals | The HTTPS API origin plus `/api/v1`, for example `https://api.example.edu/api/v1`. It is intentionally public and is compiled into each Next.js frontend during its Docker build. Rebuild both portals after changing it. |
| `NEXT_PUBLIC_DEFAULT_COLLEGE_SLUG` | Student portal | The slug of an active, approved college to use as the portal default. |

`SUPABASE_STORAGE_BUCKET_DOCS` defaults to `college-documents`. `ENVIRONMENT`, `DEBUG`, model names, embedding dimension, and SMTP transport options are set in the Blueprint. Do not copy root `.env` values into Render. The privileged `DATABASE_URL`/`DATABASE_URL_SYNC` used for owner-controlled migrations are intentionally not assigned to application services.

The student and admin Dockerfiles consume `NEXT_PUBLIC_API_URL` as a Docker build argument and their runtime server listens on Render's `PORT`. The API Dockerfile likewise binds Uvicorn to `PORT`, falling back to port 8000 for existing local Compose usage.

## Supabase, storage, HTTPS, domains, and CORS

- Use Supabase as the production database and private storage provider; the Blueprint does not create or migrate a database.
- Keep RLS enabled and forced. The runtime URL must use the least-privilege application role. Do not grant the service-role key or a database owner credential to the application role.
- Store documents in the configured private bucket and verify upload, download authorization, and cleanup from the staging deployment before production approval.
- Configure custom HTTPS domains for the API, student portal, and admin portal in Render. Wait for TLS certificates to become active before setting production origins.
- Set `ADMIN_FRONTEND_URL` to the admin origin, `BACKEND_CORS_ORIGINS` to the exact student/admin origins, and both frontend `NEXT_PUBLIC_API_URL` values to the API URL. Rebuild the frontends after setting the API URL.
- Keep Redis/Key Value in the same Render region as the API and workers. Its Blueprint IP allow-list is empty, so it is not exposed through external IP networking.
- Restrict Supabase networking to the Render egress path where supported; if static egress is unavailable on the selected Render plan, document the residual network exposure and rely on TLS, database authentication, and RLS.

## Migration and backup procedure

No production migration has been run. Before an approved production release:

1. Take a Supabase backup/snapshot and verify point-in-time recovery coverage for the project plan. Export critical schema and migration state; record the current migration boundary.
2. Restore that backup to a separate staging project and test the exact reviewed migration set there first. Do not use the application runtime role for DDL.
3. Apply only migrations explicitly approved for that release, in numeric order, using a controlled database-owner connection. Never run the whole migration directory blindly.
4. **Migration 035 (`saved_chat_answers`) remains intentionally unapplied and requires separate authorization.** Do not apply it as part of this preparation.
5. Verify the migration ledger, tables, indexes, constraints, forced RLS policies, grants, application-role access, and cross-tenant denial before deploying dependent code.
6. Preserve an encrypted backup and its restore credentials outside the repository. Test restoration to a separate project before relying on a backup for rollback.

Migrations in this project are primarily forward-only. The safe application rollback is to restore the previous application image while keeping backward-compatible additive schema in place. Do not drop columns/tables or reverse data transformations automatically. A database rollback means restoring a verified backup to a separate project and performing an explicitly approved cutover; it is not an automatic production action.

## Deployment and rollback runbook

1. Validate the Blueprint without provisioning: `render blueprints validate render.yaml` using a current Render CLI, and review the resulting resource plan.
2. Populate secrets and exact origins in a non-production Render environment. Confirm the Supabase project and Redis resources are staging-only.
3. Apply the approved staging migrations, deploy the API, worker, and exactly one Beat instance, then deploy both frontends.
4. Verify `/api/v1/health` and `/api/v1/health/ready`, API CORS preflights, student/admin sign-in, tenant-boundary checks, document upload/index/retry, scheduled-task dispatch, email delivery, and browser behavior on all three HTTPS domains.
5. Inspect logs for secret leakage, migration errors, Redis failures, worker heartbeat, repeated task execution, and failed outbound email. Confirm background schedule times are UTC and only one Beat service is running.
6. After explicit production authorization only, repeat the reviewed migration/backup process and perform a manually approved Render deployment. Automatic deploy remains disabled in this Blueprint.
7. For application rollback, redeploy the last known-good image and retain additive schema. For data corruption, stop writes and restore the verified backup to a separate database before an approved cutover. Do not run destructive down-migrations or change production data without approval.

## Current limitations

- The Blueprint has not been validated by Render's CLI/API, linked to a Render account, or deployed. Service URLs and custom domains must be filled in after service creation.
- Supabase role grants, RLS-context secret provisioning, production networking, private storage permissions, SMTP deliverability, and real provider behavior require validation in an isolated staging project.
- No production readiness claim is made. Production deployment, migration execution, backup restoration, DNS changes, and production data changes remain explicitly out of scope until approved.
