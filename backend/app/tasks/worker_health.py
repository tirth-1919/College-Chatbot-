"""Redis heartbeat used for worker readiness on Redis-compatible brokers."""

import logging
import os
import threading
import time
import uuid
from typing import Any

import redis

from app.core.config import settings

logger = logging.getLogger("college_chatbot.worker_health")
WORKER_SET_KEY = "college_chatbot:workers:active"
HEARTBEAT_PREFIX = "college_chatbot:workers:heartbeat:"
HEARTBEAT_TTL_SECONDS = 12
HEARTBEAT_INTERVAL_SECONDS = 4
BEAT_HEARTBEAT_KEY = "college_chatbot:beat:heartbeat"
ACTIVE_TASKS_KEY = "college_chatbot:workers:active_tasks"
ACTIVE_TASK_TTL_SECONDS = 7200


def _active_task_member(task_id: str) -> str:
    # A task id can be delivered twice concurrently. Keep each execution
    # separately represented so one duplicate's postrun cannot erase the
    # still-running task's health evidence.
    return f"{task_id}:{os.getpid()}:{threading.get_ident()}"

_lock = threading.Lock()
_stoppers: dict[str, threading.Event] = {}
_threads: dict[str, threading.Thread] = {}
_beat_stop: threading.Event | None = None
_beat_thread: threading.Thread | None = None
_reconcile_stop: threading.Event | None = None
_reconcile_thread: threading.Thread | None = None


def _worker_id(sender: Any) -> str:
    hostname = sender if isinstance(sender, str) else getattr(sender, "hostname", None)
    hostname = hostname or "worker"
    return f"{hostname}:{os.getpid()}"


def _write_heartbeat(worker_id: str) -> None:
    key = f"{HEARTBEAT_PREFIX}{worker_id}"
    try:
        client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
        try:
            with client.pipeline() as pipe:
                pipe.setex(key, HEARTBEAT_TTL_SECONDS, str(os.getpid()))
                pipe.sadd(WORKER_SET_KEY, worker_id)
                pipe.execute()
        finally:
            client.close()
    except Exception:
        logger.exception("Could not update Celery worker heartbeat")


def _beat_heartbeat_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        client = None
        try:
            client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
            client.setex(BEAT_HEARTBEAT_KEY, HEARTBEAT_TTL_SECONDS, str(os.getpid()))
        except Exception:
            logger.exception("Could not update Celery Beat heartbeat")
        finally:
            if client:
                client.close()
        stop.wait(HEARTBEAT_INTERVAL_SECONDS)


def on_beat_init(**_: Any) -> None:
    """Publish an expiring heartbeat from the Beat scheduler process."""
    global _beat_stop, _beat_thread
    with _lock:
        if _beat_thread and _beat_thread.is_alive():
            return
        _beat_stop = threading.Event()
        _beat_thread = threading.Thread(target=_beat_heartbeat_loop, args=(_beat_stop,),
                                        name="celery-beat-readiness-heartbeat", daemon=True)
        _beat_thread.start()


def _reconcile_loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            from app.tasks.document_tasks import run_async
            from app.services.durable_jobs import reconcile_dispatches
            run_async(reconcile_dispatches())
        except Exception:
            logger.exception("Durable task reconciliation failed")
        stop.wait(60)


def _start_reconciler() -> None:
    global _reconcile_stop, _reconcile_thread
    with _lock:
        if _reconcile_thread and _reconcile_thread.is_alive():
            return
        _reconcile_stop = threading.Event()
        _reconcile_thread = threading.Thread(target=_reconcile_loop, args=(_reconcile_stop,),
                                             name="durable-task-reconciler", daemon=True)
        _reconcile_thread.start()


def get_celery_health() -> dict[str, Any]:
    """Read Redis and expiring process heartbeats without changing queue state."""
    if not settings.SEPARATE_WORKER_ENABLED:
        return {
            "redis": "NOT VERIFIED",
            "worker_status": "DISABLED",
            "workers_online": 0,
            "worker_ids": [],
            "active_tasks": 0,
            "beat_status": "DISABLED",
        }
    if not settings.CELERY_BROKER_URL:
        return {
            "redis": "NOT CONFIGURED",
            "worker_status": "UNHEALTHY" if settings.SEPARATE_WORKER_ENABLED else "DISABLED",
            "workers_online": 0,
            "worker_ids": [],
            "active_tasks": 0,
            "beat_status": "NOT CONFIGURED",
        }
    client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
    try:
        client.ping()
        workers = []
        for raw_id in client.smembers(WORKER_SET_KEY):
            worker_id = raw_id.decode() if isinstance(raw_id, bytes) else str(raw_id)
            ttl = client.ttl(f"{HEARTBEAT_PREFIX}{worker_id}")
            if ttl and ttl > 0:
                workers.append(worker_id)
        beat_ttl = client.ttl(BEAT_HEARTBEAT_KEY)
        beat_online = bool(beat_ttl and beat_ttl > 0)
        now = time.time()
        client.zremrangebyscore(ACTIVE_TASKS_KEY, 0, now - ACTIVE_TASK_TTL_SECONDS)
        active_tasks = int(client.zcard(ACTIVE_TASKS_KEY))
        return {
            "redis": "CONNECTED",
            "worker_status": ("PROCESSING" if active_tasks else "CONNECTED") if workers else "SLEEPING",
            "workers_online": len(workers),
            "worker_ids": workers,
            "active_tasks": active_tasks,
            "beat_status": "CONNECTED" if beat_online else "NOT VERIFIED",
        }
    except Exception:
        logger.exception("Could not read Redis/Celery health state")
        return {
            "redis": "DISCONNECTED",
            "worker_status": "UNHEALTHY",
            "workers_online": 0,
            "worker_ids": [],
            "active_tasks": 0,
            "beat_status": "NOT VERIFIED",
        }
    finally:
        client.close()


def on_worker_ready(sender: Any = None, **_: Any) -> None:
    _start_reconciler()
    worker_id = _worker_id(sender)
    stop = threading.Event()

    def heartbeat_loop() -> None:
        while not stop.is_set():
            _write_heartbeat(worker_id)
            stop.wait(HEARTBEAT_INTERVAL_SECONDS)

    with _lock:
        prior = _stoppers.pop(worker_id, None)
        if prior:
            prior.set()
        _stoppers[worker_id] = stop
        thread = threading.Thread(
            target=heartbeat_loop,
            name="celery-readiness-heartbeat",
            daemon=True,
        )
        _threads[worker_id] = thread
        thread.start()


def on_worker_shutdown(sender: Any = None, **_: Any) -> None:
    worker_id = _worker_id(sender)
    with _lock:
        stop = _stoppers.pop(worker_id, None)
        thread = _threads.pop(worker_id, None)
    if stop:
        stop.set()
    if thread and thread.is_alive():
        thread.join(timeout=2)
    global _beat_stop, _beat_thread
    if _beat_stop:
        _beat_stop.set()
    if _beat_thread and _beat_thread.is_alive():
        _beat_thread.join(timeout=2)
    _beat_stop = None
    _beat_thread = None
    global _reconcile_stop, _reconcile_thread
    if _reconcile_stop:
        _reconcile_stop.set()
    if _reconcile_thread and _reconcile_thread.is_alive():
        _reconcile_thread.join(timeout=3)
    _reconcile_stop = None
    _reconcile_thread = None

    try:
        client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
        try:
            # worker_shutting_down sends the hostname as sender, while worker_ready
            # sends the consumer object; remove matching PID-qualified heartbeats.
            members = client.smembers(WORKER_SET_KEY)
            hostname = sender if isinstance(sender, str) else getattr(sender, "hostname", None)
            matching = [
                member.decode() if isinstance(member, bytes) else str(member)
                for member in members
                if str(member.decode() if isinstance(member, bytes) else member).startswith(f"{hostname}:")
            ] if hostname else [worker_id]
            if not matching:
                matching = [worker_id]
            with client.pipeline() as pipe:
                for member in matching:
                    pipe.delete(f"{HEARTBEAT_PREFIX}{member}")
                    pipe.srem(WORKER_SET_KEY, member)
                pipe.execute()
        finally:
            client.close()
    except Exception:
        logger.exception("Could not clear Celery worker heartbeat")


def on_task_prerun(sender: Any = None, task_id: str | None = None, **_: Any) -> None:
    if not task_id:
        return
    try:
        client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
        try:
            client.zadd(ACTIVE_TASKS_KEY, {_active_task_member(task_id): time.time()})
            client.expire(ACTIVE_TASKS_KEY, ACTIVE_TASK_TTL_SECONDS)
        finally:
            client.close()
    except Exception:
        logger.exception("Could not publish active task evidence")


def on_task_postrun(sender: Any = None, task_id: str | None = None, state: str | None = None, **_: Any) -> None:
    if not task_id:
        return
    headers = getattr(getattr(sender, "request", None), "headers", None) or {}
    if headers.get("durable_outbox") and headers.get("outbox_execution_token"):
        try:
            from app.tasks.document_tasks import run_async
            from app.services.durable_jobs import mark_dispatch_finished
            retries = getattr(getattr(sender, "request", None), "retries", 0)
            max_retries = getattr(sender, "max_retries", 0)
            college_id = uuid.UUID(str(headers["durable_college_id"]))
            updated = run_async(mark_dispatch_finished(
                task_id,
                college_id,
                str(headers["outbox_execution_token"]),
                success=state == "SUCCESS",
                retrying=state == "RETRY" or (state == "FAILURE" and retries < max_retries),
            ))
            if not updated:
                logger.warning("Durable dispatch completion was fenced for task %s", task_id)
        except Exception:
            logger.exception("Could not mark durable dispatch completion")
    try:
        client = redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_connect_timeout=2)
        try:
            client.zrem(ACTIVE_TASKS_KEY, _active_task_member(task_id))
        finally:
            client.close()
    except Exception:
        logger.exception("Could not clear active task evidence")
