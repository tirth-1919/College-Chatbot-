# CI and release workflows

## Automated checks

`.github/workflows/ci.yml` runs on pull requests to `main`, pushes to `main`,
`develop`, `development`, `feature/**`, and `release/**`, manual dispatch, and
calls from another workflow. It uses read-only repository permissions and
cancels superseded pull request runs.

The backend job starts the isolated PostgreSQL/Redis stack in
`docker-compose.test.yml`, applies the ordered SQL migrations and disposable
seed data, runs `backend/tests`, Bandit, pip-audit, and Python compilation.
This includes the repository's worker and RLS integration tests; these are not
live checks against production. User and admin frontend jobs run Vitest,
ESLint, TypeScript checks, npm audit, and production builds. The Docker job
builds the API/worker image and both frontend images without publishing them.
The final CI report records each job result and the triggering commit SHA.

All external Actions referenced by these two workflow files are pinned to full
commit SHAs. Update the pins deliberately when upgrading Actions.

## Release images

`.github/workflows/cd.yml` now only verifies and publishes versioned container
images to GHCR. A manual run may publish only from `main`. The old production
deployment job only printed placeholder messages and could show a false green
deployment; it has been removed. GHCR images are not currently the configured
Render deployment mechanism.

## Production deployment constraints

The checked-in `render.yaml` sets `autoDeployTrigger: off` on the API, user
portal, admin portal, and worker. This change leaves that production setting
untouched. Confirm the Render dashboard settings before enabling an
approval-gated release, since dashboard settings can differ from the checked-in
blueprint.

Before enabling a protected GitHub production deployment, configure the
`production` Environment with required reviewers and decide whether Render
auto-deploy should be disabled or otherwise coordinated. Add verified Render
API credentials/service identifiers or service-specific deploy hooks as GitHub
Environment secrets. A deploy request must then be followed by a Render
deployment-status check and live health checks for all four services. Do not
interpret an accepted hook request as a completed deployment.

## Repository settings and remaining coverage

Configure `main` branch rules in GitHub to require the CI job checks, require
reviews as desired, and enable native auto-merge. The repository's rules and
permissions could not be inspected from this workspace, so this change does
not enable automatic PR merge or push commits with a workflow token. These
settings must be confirmed before auto-merge is enabled.

There is no Playwright/E2E suite or disposable browser application setup in
the repository, so responsive and full user/admin journey coverage is not
claimed. No GitHub Actions runner can verify Render health from this local
change. Secret scanning, CodeQL, Docker image vulnerability scanning, and
license policy checks also require additional repository tooling or GitHub
security configuration; the current automated security gates are Bandit,
pip-audit, and npm audit.
