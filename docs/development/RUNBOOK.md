# Local Development Runbook

Step-by-step instructions for running the backend and frontend applications locally.

---

## 1. Prerequisites
- **Node.js**: v18+ or v24+ (Node `v24.18.0` detected).
- **Python**: 3.11+ or 3.12+ (Download from python.org with "Add to PATH" checked).
- **Redis**: Local or isolated Docker service.
- **PostgreSQL**: The guarded loopback test database with `pgvector` enabled.

---

## 2. Environment Configuration
1. Use the repository's isolated local test stack for database-backed development and tests. PostgreSQL and Redis stay on an internal Docker network; dedicated relays publish only `127.0.0.1:54322` and `127.0.0.1:63799`. The test harness requires the root `.env.test.local` and validates a loopback-only `127.0.0.1:54322/postgres` target before tests run.
2. Do not use production Supabase credentials for development or tests. Never copy production secrets into a local `.env` file. For local API work, configure only disposable local credentials and local service endpoints; keep provider credentials server-side and unset unless explicitly testing provider integration.
3. Backend pytest sets `ENVIRONMENT=test`, removes inherited hosted database settings, and fails closed if the isolated test safety guard or signed RLS context configuration is invalid.
4. Install backend development and test dependencies with `python -m pip install -r backend/requirements-dev.txt`. The production backend image installs only `backend/requirements.txt`, which contains runtime dependencies.

---

## 3. Starting the Backend API
```powershell
# Navigate to backend directory
cd backend

# From the repository root, activate the existing environment and retain test isolation.
..\.venv\Scripts\Activate.ps1

# Start FastAPI development server
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
API Documentation will be live at: `http://localhost:8000/docs` (local development only; do not expose publicly).

If the service is deployed behind a reverse proxy, configure the ASGI server to
trust forwarded client headers only from the proxy's explicit IP addresses. The
API rate limiter ignores untrusted `X-Forwarded-For` values.

---

## 4. Starting the User Frontend
Open a new PowerShell terminal:
```powershell
cd apps\user-frontend
npm install
npm run dev
```
User application will be live at: `http://localhost:3000`

---

## 5. Starting the Admin Frontend
Open a new PowerShell terminal:
```powershell
cd apps\admin-frontend
npm install
npm run dev -- -p 3001
```
Admin Portal will be live at: `http://localhost:3001`

## 6. Safe verification

- Run backend tests from the repository root so `backend/tests/conftest.py` applies the fail-closed isolated database guard.
- Use `npx tsc --noEmit` and `npm run build` in each frontend directory for local static verification.
- Each frontend build prepares a runnable Next.js standalone package, including its `public` and `.next/static` assets. Start that package with `node .next/standalone/server.js`, binding `HOSTNAME=127.0.0.1` for local-only verification.
- Never use this runbook to select a production database, apply production migrations, or seed college data.

