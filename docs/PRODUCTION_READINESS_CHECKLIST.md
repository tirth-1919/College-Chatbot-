# Production Deployment Gate Checklist

**Product:** AI FAQ Chat Bot
**Status:** Not approved for production deployment. This checklist records required evidence and launch gates; it is not a certification.

## Current local evidence

- Backend automated tests have been run against the guarded isolated test database. See the current engineering handoff for the exact result.
- Both frontend TypeScript checks and production builds must pass on the final commit candidate.
- Local database contents do not include approved AIT or RCTI academic courses or fee schedules. Do not load unverified catalogue data.
- No production database connection, production migration, or deployment has been performed as part of local development.
- External provider availability, production credentials, cloud storage, and deployed background workers have not been verified here.

## Required gates before a production release

1. **Institutional approval:** Have each college owner supply and approve course names, course identifiers, semesters, academic years, fee types, amounts, effective dates, and official source documents. Enter records as pending and retain approver identity and audit history.
2. **Environment separation:** Provision separate development, staging, and production secrets in a managed secret store. Verify production URLs by an authorized operator in the deployment pipeline; never copy local test credentials to production.
3. **Database change review:** Review every migration and its rollback/backup plan. Take a verified backup, apply only through the approved production deployment process, and verify RLS policies and grants afterward. Never disable RLS or grant `BYPASSRLS` to the application role.
4. **Security review:** Re-run authentication, authorization, tenant-isolation, RLS, upload, document, chat-history, rate-limit, prompt-injection, and secret-redaction tests in a production-like isolated staging environment.
5. **Provider readiness:** Configure provider credentials outside the repository, validate provider order and bounded timeouts/retries, and verify that total provider failure returns a safe unavailable response.
6. **Operational readiness:** Verify health/readiness probes, worker and queue recovery, structured logs and redaction, alerting, backup restoration, capacity limits, and incident ownership.
7. **Application acceptance:** Run student and admin end-to-end workflows with approved test tenants and data; verify citations, source labels, unanswered-question review, crawler/PDF approvals, gallery images, and responsive portal behavior.
8. **Frontend artifact packaging:** Package each Next.js standalone server together with its generated `public` and `.next/static` assets, then verify hydration and client-side forms from the packaged artifact.
9. **Release controls:** Pin reviewed artifacts, document the release and rollback owner, run post-deployment smoke tests, and monitor before enabling student traffic.

## Prohibited deployment shortcuts

- Do not deploy with demo or invented academic records.
- Do not put provider keys or database credentials in frontend variables or source control.
- Do not run migrations from developer workstations against production.
- Do not treat passing local tests or a successful frontend build as production sign-off.

