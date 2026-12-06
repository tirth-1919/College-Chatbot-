"""Celery Background Worker Application Configuration.

Configures Celery distributed task queue using Redis broker and result backend.
"""

import importlib
import os
import threading
from typing import Any
import uuid
from app.core.config import settings
from celery.schedules import crontab
from celery.signals import after_task_publish, beat_embedded_init, beat_init, task_postrun, task_prerun, worker_ready, worker_shutting_down
from app.tasks.worker_health import on_beat_init, on_task_postrun, on_task_prerun, on_worker_ready, on_worker_shutdown
from app.services.worker_wakeup import request_worker_wakeup

OUTBOX_RENEW_SECONDS = 20

# Dynamically import Celery with fallback for local environments without celery installed
try:
    _celery_mod = importlib.import_module("celery")
    Celery = getattr(_celery_mod, "Celery")
    CeleryTask = getattr(_celery_mod, "Task")
    CeleryRetry = getattr(importlib.import_module("celery.exceptions"), "Retry")
except Exception:
    class CeleryRetry(Exception):
        pass

    class CeleryTask:
        request: Any = None
        def __call__(self, *args: Any, **kwargs: Any):
            return self.run(*args, **kwargs)

    class Celery:  # type: ignore
        """Fallback mock for environments without Celery installed."""
        def __init__(self, *args: Any, **kwargs: Any):
            self.conf = {}
        def task(self, *args: Any, **kwargs: Any):
            def decorator(fn: Any):
                fn.delay = fn
                return fn
            return decorator

# Initialize Celery Application
celery_app = Celery(
    "college_chatbot",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        "app.tasks.crawler_tasks",
        "app.tasks.document_tasks",
        "app.tasks.session_tasks",
        "app.tasks.conversation_summary_tasks",
        "app.tasks.answer_quality_tasks",
        "app.tasks.knowledge_gap_report_tasks",
        "app.tasks.knowledge_tasks",
        "app.tasks.website_reindex_tasks",
        "app.tasks.monthly_health_report_tasks",
        "app.tasks.faq_draft_tasks",
    ],
)


class DurableDispatchTask(CeleryTask):
    """Reject duplicate delivery for outbox-backed tasks before side effects."""
    abstract = True

    def __call__(self, *args: Any, **kwargs: Any):
        task_id = getattr(getattr(self, "request", None), "id", None)
        headers = getattr(getattr(self, "request", None), "headers", None) or {}
        if task_id and headers.get("durable_outbox"):
            try:
                college_id = uuid.UUID(str(headers["durable_college_id"]))
                from app.tasks.document_tasks import run_async
                from app.services.durable_jobs import claim_dispatch_execution
                token = run_async(
                    claim_dispatch_execution(str(task_id), college_id)
                )
                if token is False:
                    return {"success": True, "status": "DUPLICATE_DELIVERY"}
                if token is None:
                    raise RuntimeError("Durable outbox record is missing")
            except Exception:
                # Fail closed for outbox tasks only; a transient DB outage must
                # leave the message retryable instead of running unfenced.
                raise
            headers["outbox_execution_token"] = token
            stop = threading.Event()
            lost = threading.Event()
            from app.tasks.execution_context import set_lease_lost_event
            set_lease_lost_event(lost)

            def renew() -> None:
                while not stop.wait(OUTBOX_RENEW_SECONDS):
                    try:
                        from app.tasks.document_tasks import run_async
                        from app.services.durable_jobs import renew_dispatch_execution
                        if not run_async(
                            renew_dispatch_execution(
                                str(task_id), college_id, str(token)
                            )
                        ):
                            lost.set()
                            return
                    except Exception:
                        lost.set()
                        return

            heartbeat = threading.Thread(target=renew, name="durable-outbox-lease", daemon=True)
            heartbeat.start()
            try:
                try:
                    result = super().__call__(*args, **kwargs)
                    if lost.is_set():
                        raise RuntimeError("Durable outbox execution lease ownership was lost")
                    # A final renewal both proves the lease stayed live through
                    # business completion and leaves enough time for postrun ack.
                    from app.tasks.document_tasks import run_async
                    from app.services.durable_jobs import renew_dispatch_execution
                    if not run_async(
                        renew_dispatch_execution(
                            str(task_id), college_id, str(token)
                        )
                    ):
                        lost.set()
                        raise RuntimeError("Durable outbox execution lease ownership was lost")
                    from app.services.durable_jobs import mark_dispatch_finished
                    if not run_async(
                        mark_dispatch_finished(
                            str(task_id), college_id, str(token), success=True
                        )
                    ):
                        lost.set()
                        raise RuntimeError("Durable outbox execution lease ownership was lost")
                    headers.pop("outbox_execution_token", None)
                    return result
                except CeleryRetry:
                    if lost.is_set():
                        raise RuntimeError(
                            "Durable outbox execution lease ownership was lost"
                        )
                    from app.services.durable_jobs import mark_dispatch_finished
                    if not run_async(
                        mark_dispatch_finished(
                            str(task_id),
                            college_id,
                            str(token),
                            success=False,
                            retrying=True,
                        )
                    ):
                        lost.set()
                        raise RuntimeError(
                            "Durable outbox execution lease ownership was lost"
                        )
                    raise
                except Exception as exc:
                    if lost.is_set():
                        raise
                    from app.services.durable_jobs import mark_dispatch_finished
                    if not run_async(
                        mark_dispatch_finished(
                            str(task_id),
                            college_id,
                            str(token),
                            success=False,
                            error=type(exc).__name__,
                        )
                    ):
                        lost.set()
                        raise RuntimeError(
                            "Durable outbox execution lease ownership was lost"
                        ) from exc
                    raise
            finally:
                stop.set()
                heartbeat.join(timeout=2)
                set_lease_lost_event(None)
        return super().__call__(*args, **kwargs)


celery_app.Task = DurableDispatchTask

# Celery Configuration Settings
if hasattr(celery_app, "conf") and hasattr(celery_app.conf, "update"):
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        task_time_limit=3600,        # 1 hour hard limit
        task_soft_time_limit=3000,   # 50 minutes soft limit
        worker_prefetch_multiplier=1,
        worker_concurrency=4,
        # Redis-compatible legacy brokers can reject the expiring pidbox queue's
        # Lua binding script. Readiness is tracked by our explicit Redis heartbeat.
        worker_enable_remote_control=False,
        beat_schedule={
            "archive-inactive-chat-sessions-hourly": {
                "task": "app.tasks.session_tasks.archive_inactive_sessions_task",
                "schedule": crontab(minute=0),
            },
            "weekly-knowledge-gap-reports": {
                "task": "app.tasks.knowledge_gap_report_tasks.send_weekly_knowledge_gap_reports_task",
                "schedule": crontab(day_of_week="mon", hour=8, minute=0),
            },
            "daily-website-reindex-check": {
                "task": "app.tasks.website_reindex_tasks.schedule_due_website_crawls_task",
                "schedule": crontab(hour=6, minute=0),
            },
            "monthly-college-health-reports": {
                "task": "app.tasks.monthly_health_report_tasks.send_monthly_health_reports_task",
                "schedule": crontab(day_of_month="1", hour=8, minute=0),
            },
            "weekly-verified-faq-drafts": {
                "task": "app.tasks.faq_draft_tasks.create_weekly_verified_faq_drafts_task",
                "schedule": crontab(day_of_week="tue", hour=9, minute=0),
            },
        },
        task_routes={
            "app.tasks.crawler_tasks.*": {"queue": "crawlers"},
            "app.tasks.document_tasks.*": {"queue": "documents"},
        },
    )

worker_ready.connect(on_worker_ready, weak=False)
worker_shutting_down.connect(on_worker_shutdown, weak=False)
beat_init.connect(on_beat_init, weak=False)
beat_embedded_init.connect(on_beat_init, weak=False)
task_prerun.connect(on_task_prerun, weak=False)
task_postrun.connect(on_task_postrun, weak=False)


@after_task_publish.connect(weak=False)
def wake_separate_worker_after_publish(*_: Any, **__: Any) -> None:
    """Wake the separate worker for every producer, after Redis accepts a task."""
    if settings.CELERY_PUBLISHING_ENABLED and settings.SEPARATE_WORKER_ENABLED and not settings.CELERY_WORKERS_ENABLED and settings.WORKER_WAKE_URL:
        request_worker_wakeup()

