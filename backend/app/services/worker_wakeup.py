"""Best-effort wake-up of the separate Celery worker web service.

The database job row and Redis publication remain authoritative for dispatch.
Wake-up is only a demand signal; a failure here never deletes or marks a job
complete. The endpoint accepts no task payload.
"""

import logging
import time
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger("college_chatbot.worker_wakeup")


def request_worker_wakeup() -> dict[str, Any]:
    """Request a worker start with bounded retries after a cold start."""
    if not settings.WORKER_WAKE_URL or not settings.WORKER_WAKE_SECRET:
        return {"configured": False, "woken": False, "reason": "not_configured"}

    url = settings.WORKER_WAKE_URL.rstrip("/") + "/wake"
    headers = {"X-Worker-Wakeup-Secret": settings.WORKER_WAKE_SECRET.get_secret_value()}
    last_error: str | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=httpx.Timeout(3.0, connect=2.0)) as client:
                response = client.post(url, headers=headers)
            if response.is_success:
                return {"configured": True, "woken": True, "attempt": attempt + 1}
            last_error = f"HTTP {response.status_code}"
        except Exception as exc:  # wake-up is advisory; do not fail the job
            last_error = type(exc).__name__
        if attempt < 2:
            time.sleep(0.5 * (attempt + 1))

    logger.warning("Worker wake-up did not succeed: %s", last_error)
    return {"configured": True, "woken": False, "reason": last_error or "unknown"}
