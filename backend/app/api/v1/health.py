"""Production Health and Readiness Probe API Router.

Provides real-time liveness and readiness telemetry for Kubernetes, Docker, and load balancers.
Safe for public monitoring probes: Never exposes internal hostnames, passwords, or stack traces.
"""

import asyncio
import time
from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.database.session import get_db
from app.schemas.common import HealthResponse, ReadinessResponse
from app.core.config import settings
from app.core.logging import logger
from app.tasks.worker_health import (
    ACTIVE_TASKS_KEY,
    ACTIVE_TASK_TTL_SECONDS,
    BEAT_HEARTBEAT_KEY,
    HEARTBEAT_PREFIX,
    WORKER_SET_KEY,
)
from app.services.storage_service import document_storage_service

router = APIRouter(prefix="/health", tags=["System Health"])


@router.get(
    "",
    response_model=HealthResponse,
    summary="Liveness probe: verifies process is alive",
)
async def check_liveness(session: AsyncSession = Depends(get_db)):
    """Liveness probe: confirms the FastAPI application server process is responsive."""
    db_connected = False
    try:
        result = await session.execute(text("SELECT 1"))
        if result.scalar() == 1:
            db_connected = True
    except Exception as err:
        logger.warning("Database liveness check failed: %s", str(err))
        db_connected = False

    return HealthResponse(
        status="healthy" if db_connected else "degraded",
        service=settings.PROJECT_NAME,
        environment=settings.ENVIRONMENT,
        version="1.0.0",
        database_connected=db_connected,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe: validates all downstream dependencies",
)
async def check_readiness(
    response: Response,
    session: AsyncSession = Depends(get_db),
):
    """Readiness probe for core dependencies and any explicitly enabled workers."""
    checks = {
        "database": False,
        "redis": False,
        "worker": False,
        "storage": False,
        "background_workers_enabled": settings.SEPARATE_WORKER_ENABLED,
        "worker_status": "DISABLED" if not settings.SEPARATE_WORKER_ENABLED else "SLEEPING",
    }

    # 1. Probe PostgreSQL Database
    try:
        result = await session.execute(text("SELECT 1"))
        if result.scalar() == 1:
            checks["database"] = True
    except Exception as err:
        logger.error("Readiness check: PostgreSQL database unreachable: %s", str(err))
        checks["database"] = False

    # Verify local storage access or read-only access to the configured private
    # bucket, with a bounded duration so a storage outage cannot hang readiness.
    try:
        checks["storage"] = await asyncio.wait_for(
            asyncio.to_thread(document_storage_service.check_health), timeout=3.0
        )
    except Exception:
        logger.warning("Readiness check: document storage unavailable")
        checks["storage"] = False

    # 2. Probe Redis In-Memory Cache & Broker
    try:
        import redis.asyncio as aioredis
        r = aioredis.from_url(settings.REDIS_URL, socket_timeout=2.0)
        pong = await r.ping()
        checks["redis"] = bool(pong)
        await r.aclose()
    except Exception as err:
        logger.warning("Readiness check: Redis broker unreachable (%s)", str(err))
        checks["redis"] = False

    # Celery remains available for full deployments; a workerless deployment
    # must report that state without preventing the API from serving core routes.
    if settings.SEPARATE_WORKER_ENABLED and checks["redis"]:
        worker_redis = None
        try:
            worker_redis = aioredis.from_url(settings.CELERY_BROKER_URL, socket_timeout=2.0)
            worker_ids = await worker_redis.smembers(WORKER_SET_KEY)
            heartbeat_keys = [
                HEARTBEAT_PREFIX + (worker_id.decode() if isinstance(worker_id, bytes) else str(worker_id))
                for worker_id in worker_ids
            ]
            heartbeats = await worker_redis.mget(heartbeat_keys) if heartbeat_keys else []
            checks["worker"] = any(heartbeats)
            if checks["worker"]:
                await worker_redis.zremrangebyscore(
                    ACTIVE_TASKS_KEY, 0, time.time() - ACTIVE_TASK_TTL_SECONDS
                )
                active_count = await worker_redis.zcard(ACTIVE_TASKS_KEY)
                checks["worker_status"] = "PROCESSING" if active_count else "CONNECTED"
            else:
                beat_ttl = await worker_redis.ttl(BEAT_HEARTBEAT_KEY)
                checks["worker_status"] = "STARTING" if beat_ttl and beat_ttl > 0 else "SLEEPING"
        except Exception as err:
            logger.warning("Readiness check: Celery worker heartbeat unavailable (%s)", str(err))
            checks["worker"] = False
            checks["worker_status"] = "UNHEALTHY"
        finally:
            if worker_redis:
                await worker_redis.aclose()

    is_all_ready = (
        checks["database"]
        and checks["redis"]
        and checks["storage"]
        # API readiness is deliberately independent from the separately hosted
        # free worker, whose sleep/wake lifecycle is reported above.
    )
    if not is_all_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if is_all_ready else "not_ready",
        service=settings.PROJECT_NAME,
        environment=settings.ENVIRONMENT,
        version="1.0.0",
        checks=checks,
    )
