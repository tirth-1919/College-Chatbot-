"""Celery Background Worker Application Configuration.

Configures Celery distributed task queue using Redis broker and result backend.
"""

import importlib
import os
from typing import Any
from app.core.config import settings
from celery.schedules import crontab
from celery.signals import beat_embedded_init, beat_init, worker_ready, worker_shutting_down
from app.tasks.worker_health import on_beat_init, on_worker_ready, on_worker_shutdown

# Dynamically import Celery with fallback for local environments without celery installed
try:
    _celery_mod = importlib.import_module("celery")
    Celery = getattr(_celery_mod, "Celery")
except Exception:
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

