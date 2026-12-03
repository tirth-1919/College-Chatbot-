"""Fail-closed environment selection for every backend pytest invocation.

This executes before backend test modules import application settings or
database engines. It delegates URL and disposable-credential checks to the
same guard used by the local integration runner.
"""

import os
from pathlib import Path
import sys


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Select test mode before application Settings chooses a dotenv file. Remove
# inherited cloud/database targets before the shared test harness loads its
# validated .env.test.local values.
os.environ["ENVIRONMENT"] = "test"
for name in (
    "DATABASE_URL",
    "DATABASE_APP_ROLE_URL",
    "DATABASE_URL_SYNC",
    "REDIS_URL",
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
    "SUPABASE_STORAGE_BUCKET_DOCS",
):
    os.environ.pop(name, None)

from tests.config import DATABASE_APP_ROLE_URL, verify_safety_guard  # noqa: E402

if verify_safety_guard().get("status") != "SAFE":
    raise RuntimeError("Backend pytest stopped: isolated database safety guard failed.")

# Never give tests an administrative database URL, even though the harness
# validates one for its separate opt-in integration utilities.
os.environ["DATABASE_URL"] = DATABASE_APP_ROLE_URL
os.environ["DATABASE_APP_ROLE_URL"] = DATABASE_APP_ROLE_URL
os.environ.pop("DATABASE_URL_SYNC", None)

rls_secret = os.environ.get("RLS_CONTEXT_SECRET", "")
try:
    if len(bytes.fromhex(rls_secret)) != 32:
        raise ValueError
except ValueError as exc:
    raise RuntimeError(
        "Backend pytest stopped: isolated RLS signing key is missing or malformed."
    ) from exc
