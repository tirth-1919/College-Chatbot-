"""Separate Render Web Service for the Celery worker.

This process exposes only health and a secret-protected wake signal. It never
accepts task arguments. Celery obtains task arguments from Redis messages and
authoritative PostgreSQL job records.
"""

import asyncio
import hmac
import logging
import os
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response, status

from app.core.config import settings
from app.services.process_control import ProcessTreeGuard, process_creation_options
from app.tasks.worker_health import get_celery_health

_worker_process: subprocess.Popen[bytes] | None = None
_worker_process_guard: ProcessTreeGuard | None = None
_process_lock = asyncio.Lock()
_supervisor_task: asyncio.Task | None = None
_shutdown_requested = False
_worker_started_at: float | None = None
logger = logging.getLogger("college_chatbot.worker_service")


def _process_status() -> str:
    if _worker_process is None:
        return "STOPPED"
    if _worker_process.poll() is None:
        return "RUNNING"
    return "EXITED"


def _start_worker() -> bool:
    global _worker_process, _worker_process_guard, _worker_started_at
    if _process_status() == "RUNNING":
        return False
    if _worker_process is not None:
        _stop_worker()
    command = [
        sys.executable,
        "-m",
        "celery",
        "-A",
        "app.tasks.celery_app:celery_app",
        "worker",
        "--beat",
        "--schedule=/app/celerybeat/celerybeat-schedule",
        "--queues=celery,crawlers,documents",
        "--loglevel=INFO",
        "--pool=solo",
        "--concurrency=1",
        "--hostname=render-free-worker@%h",
    ]
    process = subprocess.Popen(
        command, cwd=os.getcwd(), **process_creation_options()
    )
    try:
        guard = ProcessTreeGuard(process)
    except BaseException:
        process.kill()
        process.wait(timeout=5)
        raise
    _worker_process = process
    _worker_process_guard = guard
    _worker_started_at = time.monotonic()
    return True


def _stop_worker() -> None:
    global _worker_process, _worker_process_guard, _worker_started_at
    process = _worker_process
    guard = _worker_process_guard
    _worker_process = None
    _worker_process_guard = None
    _worker_started_at = None
    if not process:
        return
    if guard:
        try:
            guard.terminate(
                grace_seconds=settings.WORKER_SHUTDOWN_TIMEOUT_SECONDS
            )
        finally:
            guard.close()
    elif process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=settings.WORKER_SHUTDOWN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _worker_state(
    health: dict[str, Any], *, now: float | None = None
) -> str:
    if not settings.SEPARATE_WORKER_ENABLED:
        return "DISABLED"
    process_status = _process_status()
    if process_status == "EXITED":
        return "UNHEALTHY"
    if process_status == "STOPPED":
        return "SLEEPING"
    if health.get("redis") != "CONNECTED":
        return "UNHEALTHY"

    worker_status = health.get("worker_status")
    worker_ids = health.get("worker_ids") or []
    child_pid = getattr(_worker_process, "pid", None)
    child_heartbeat = child_pid is not None and any(
        str(worker_id).rsplit(":", 1)[-1] == str(child_pid)
        for worker_id in worker_ids
    )
    if child_heartbeat and worker_status == "PROCESSING":
        return "PROCESSING"
    if child_heartbeat and worker_status == "CONNECTED":
        return "CONNECTED"

    started_at = _worker_started_at
    if started_at is None:
        return "UNHEALTHY"
    current_time = time.monotonic() if now is None else now
    if current_time - started_at < settings.WORKER_STARTUP_GRACE_SECONDS:
        return "STARTING"
    return "UNHEALTHY"


async def _supervise_worker() -> None:
    """Restart exited or heartbeat-stale children with bounded backoff."""
    delay = 1
    while not _shutdown_requested:
        process_status = _process_status()
        health_data = None
        worker_status = None
        if process_status == "RUNNING":
            health_data = await asyncio.to_thread(get_celery_health)
            worker_status = _worker_state(health_data)
            if (
                worker_status == "UNHEALTHY"
                and health_data.get("redis") == "CONNECTED"
            ):
                logger.error("Celery child is running without a live worker heartbeat")
                async with _process_lock:
                    if _process_status() == "RUNNING" and not _shutdown_requested:
                        await asyncio.to_thread(_stop_worker)
                delay = min(delay * 2, 60)
                await asyncio.sleep(delay)
                continue
            if worker_status in {"CONNECTED", "PROCESSING"}:
                delay = 1
            await asyncio.sleep(2)
            continue

        if process_status == "EXITED":
            await asyncio.sleep(delay)
            if _shutdown_requested:
                break
            delay = min(delay * 2, 60)
        async with _process_lock:
            if _process_status() != "RUNNING" and not _shutdown_requested:
                try:
                    _start_worker()
                except Exception:
                    logger.exception("Could not start the Celery worker subprocess")
                    delay = min(delay * 2, 30)
        if _process_status() != "RUNNING" and not _shutdown_requested:
            await asyncio.sleep(delay)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _supervisor_task, _shutdown_requested
    _shutdown_requested = False
    if settings.SEPARATE_WORKER_ENABLED:
        async with _process_lock:
            _start_worker()
        _supervisor_task = asyncio.create_task(_supervise_worker(), name="celery-child-supervisor")
    try:
        yield
    finally:
        _shutdown_requested = True
        if _supervisor_task:
            _supervisor_task.cancel()
            await asyncio.gather(_supervisor_task, return_exceptions=True)
            _supervisor_task = None
        await asyncio.to_thread(_stop_worker)


app = FastAPI(title="College Chatbot Worker Service", lifespan=lifespan)


@app.get("/health")
async def health(response: Response) -> dict[str, Any]:
    health_data = await asyncio.to_thread(get_celery_health)
    worker_status = _worker_state(health_data)
    if worker_status == "UNHEALTHY":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": worker_status,
        "process": _process_status(),
        "port": settings.WORKER_HTTP_PORT,
        "active_tasks": health_data.get("active_tasks", 0),
        "celery": health_data,
        "free_tier": {
            "sleep_after_idle_minutes": 15,
            "monthly_shared_instance_hours": 750,
            "always_on": False,
        },
    }


@app.post("/wake", status_code=status.HTTP_202_ACCEPTED)
async def wake(x_worker_wakeup_secret: str | None = Header(default=None)):
    configured = settings.WORKER_WAKE_SECRET
    if not configured or not x_worker_wakeup_secret or not hmac.compare_digest(
        x_worker_wakeup_secret, configured.get_secret_value()
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    async with _process_lock:
        started = await asyncio.to_thread(_start_worker)
    return {"accepted": True, "started": started}


def main() -> None:
    import uvicorn

    # Uvicorn owns SIGTERM/SIGINT and runs lifespan cleanup after its graceful
    # shutdown window; the Celery child is then drained before any forced kill.
    uvicorn.run(app, host=settings.WORKER_HTTP_HOST, port=settings.WORKER_HTTP_PORT)


if __name__ == "__main__":
    main()
