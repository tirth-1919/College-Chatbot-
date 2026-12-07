"""Regression coverage for the Phase 20.1 durable worker reliability controls."""

import asyncio
import importlib
import threading
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class _Session:
    def __init__(self, rowcount=1, scalar=None):
        self.rowcount = rowcount
        self.scalar = scalar
        self.statements = []

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params or {}))
        return SimpleNamespace(rowcount=self.rowcount, scalar_one_or_none=lambda: self.scalar)


def _tenant_session_factory(session, calls):
    @asynccontextmanager
    async def fake_tenant_session(college_id=None, **kwargs):
        calls.append((college_id, kwargs))
        yield session
    return fake_tenant_session


def test_durable_crawl_and_index_tasks_use_late_ack_at_runtime():
    from app.tasks.celery_app import celery_app

    importlib.import_module("app.tasks.crawler_tasks")
    importlib.import_module("app.tasks.knowledge_tasks")
    task_names = (
        "app.tasks.crawler_tasks.run_website_crawl_job",
        "app.tasks.knowledge_tasks.process_website_knowledge_task",
        "app.tasks.knowledge_tasks.process_document_knowledge_task",
    )
    for task_name in task_names:
        task = celery_app.tasks[task_name]
        assert task.acks_late is True
        assert task.reject_on_worker_lost is True


def test_durable_task_persists_completion_before_returning_to_late_ack():
    from app.services import durable_jobs
    from app.tasks.celery_app import DurableDispatchTask, celery_app

    events = []

    class ExampleTask(DurableDispatchTask):
        def run(self):
            events.append("business-work")
            return "done"

    ExampleTask.bind(celery_app)
    task = ExampleTask()

    async def finish(*_args, **_kwargs):
        events.append("durable-completion")
        return True

    with (
        patch.object(
            durable_jobs, "claim_dispatch_execution",
            new=AsyncMock(return_value="execution-token"),
        ),
        patch.object(
            durable_jobs, "renew_dispatch_execution",
            new=AsyncMock(return_value=True),
        ),
        patch.object(durable_jobs, "mark_dispatch_finished", new=finish),
        patch("app.tasks.document_tasks.run_async", side_effect=lambda coro: asyncio.run(coro)),
    ):
        task.push_request(
            id="outbox-ack-order",
            headers={
                "durable_outbox": True,
                "durable_college_id": str(uuid.uuid4()),
            },
        )
        try:
            assert task() == "done"
        finally:
            task.pop_request()

    assert events == ["business-work", "durable-completion"]


@pytest.mark.asyncio
async def test_api_can_publish_when_local_celery_worker_is_disabled(monkeypatch):
    from app.core.config import settings
    from app.services import durable_jobs

    monkeypatch.setattr(settings, "CELERY_WORKERS_ENABLED", False)
    monkeypatch.setattr(settings, "CELERY_PUBLISHING_ENABLED", True)
    order = []

    async def persist(**_):
        order.append("persisted")
        return uuid.uuid4()

    async def publish(_):
        order.append("published")
        return "CELERY"

    with patch.object(durable_jobs, "enqueue_dispatch", side_effect=persist), \
         patch.object(durable_jobs, "publish_dispatch", side_effect=publish):
        result = await durable_jobs.queue_durable_task(
            college_id=uuid.uuid4(), task_name="existing.task", args=[], dedupe_key="test"
        )
    assert result == "CELERY"
    assert order == ["persisted", "published"]


@pytest.mark.asyncio
async def test_redis_unavailable_keeps_task_pending_and_retries_boundedly(monkeypatch):
    from app.services import durable_jobs
    attempts = []

    async def reconcile(**_):
        attempts.append(1)
        return {"published": 0 if len(attempts) < 3 else 1}

    with patch.object(durable_jobs, "reconcile_dispatches", side_effect=reconcile), \
         patch.object(durable_jobs.asyncio, "sleep", new=AsyncMock()):
        result = await durable_jobs.publish_dispatch(uuid.uuid4())
    assert result == "CELERY"
    assert len(attempts) == 3


@pytest.mark.asyncio
async def test_persisted_intent_remains_pending_when_broker_never_recovers():
    from app.services import durable_jobs
    with patch.object(durable_jobs, "enqueue_dispatch", new=AsyncMock(return_value=uuid.uuid4())), \
         patch.object(durable_jobs, "publish_dispatch", new=AsyncMock(return_value="PENDING")), \
         patch.object(durable_jobs.asyncio, "sleep", new=AsyncMock()):
        result = await durable_jobs.queue_durable_task(
            college_id=uuid.uuid4(), task_name="existing.task", args=[], dedupe_key="offline"
        )
    assert result == "PENDING"


@pytest.mark.asyncio
async def test_reconciler_uses_stable_id_for_publish_ack_crash_recovery(monkeypatch):
    from app.services import durable_jobs
    dispatch_id = uuid.uuid4()
    rows = [{"id": dispatch_id, "college_id": uuid.uuid4(),
             "task_name": "app.tasks.crawler_tasks.run_website_crawl_job",
             "task_args": [], "queue_name": "crawlers", "lease_token": "fence",
             "attempts": 1, "countdown_seconds": 0}]
    session = _Session()
    calls = []
    monkeypatch.setattr(durable_jobs, "_backfill_legacy_pending_jobs", AsyncMock(return_value=0))
    monkeypatch.setattr(durable_jobs, "_claim_dispatches", AsyncMock(return_value=rows))
    monkeypatch.setattr(durable_jobs, "tenant_session", _tenant_session_factory(session, calls))
    send = MagicMock()
    with patch("app.tasks.celery_app.celery_app.send_task", send):
        result = await durable_jobs.reconcile_dispatches()
    assert result["published"] == 1
    assert send.call_args.kwargs["task_id"] == str(dispatch_id)
    assert send.call_args.kwargs["queue"] == "crawlers"
    assert send.call_args.kwargs["headers"] == {
        "durable_outbox": True,
        "durable_college_id": str(rows[0]["college_id"]),
    }
    assert any("lease_token=:token" in sql for sql, _ in session.statements)


@pytest.mark.asyncio
async def test_pending_crawl_recovery_is_tenant_scoped_and_dispatch_deduplicated(monkeypatch):
    from app.services import durable_jobs

    college_id, job_id, source_id, user_id = (uuid.uuid4() for _ in range(4))
    statements = []
    session_calls = []

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class RecoverySession:
        async def execute(self, statement, params=None):
            sql = str(statement)
            params = params or {}
            statements.append((sql, params))
            if "FROM worker_reconciliation_tenants" in sql:
                return Rows([SimpleNamespace(college_id=college_id)])
            if "FROM crawl_jobs j" in sql:
                return Rows([SimpleNamespace(
                    id=job_id, college_id=college_id, source_id=source_id,
                    initiated_by_user_id=user_id,
                )])
            if "FROM documents d" in sql:
                return Rows([])
            if "INSERT INTO durable_task_outbox" in sql:
                return SimpleNamespace(rowcount=1)
            raise AssertionError(f"Unexpected recovery query: {sql}")

    @asynccontextmanager
    async def worker_session(tenant_id=None):
        session_calls.append(tenant_id)
        yield RecoverySession()

    monkeypatch.setattr(durable_jobs, "_worker_session", worker_session)
    assert await durable_jobs._backfill_legacy_pending_jobs() == 1
    assert await durable_jobs._backfill_legacy_pending_jobs() == 1

    inserts = [(sql, params) for sql, params in statements if "INSERT INTO durable_task_outbox" in sql]
    assert len(inserts) == 2
    assert all(params["dedupe_key"] == f"crawl-reconcile:{job_id}" for _, params in inserts)
    assert all("ON CONFLICT (college_id, dedupe_key) DO NOTHING" in sql for sql, _ in inserts)
    assert all(params["college_id"] == str(college_id) for _, params in inserts)
    assert session_calls == [None, college_id, None, college_id]
    assert not any("INSERT INTO crawl_jobs" in sql for sql, _ in statements)


def test_duplicate_delivery_is_rejected_before_task_business_logic():
    from app.tasks.celery_app import DurableDispatchTask

    class ExampleTask(DurableDispatchTask):
        request = SimpleNamespace(
            id="outbox-id",
            headers={
                "durable_outbox": True,
                "durable_college_id": str(uuid.uuid4()),
            },
        )
        run = MagicMock(return_value="ran")

    def reject_duplicate(coro):
        coro.close()
        return False

    with patch("app.tasks.document_tasks.run_async", side_effect=reject_duplicate):
        result = ExampleTask()()
    assert result["status"] == "DUPLICATE_DELIVERY"
    ExampleTask.run.assert_not_called()


def test_durable_retry_is_recorded_before_celery_retry_and_later_success():
    celery_module = importlib.import_module("app.tasks.celery_app")
    from app.tasks.celery_app import DurableDispatchTask

    headers = {
        "durable_outbox": True,
        "durable_college_id": str(uuid.uuid4()),
    }
    attempts = 0

    class ExampleTask(DurableDispatchTask):
        def run(self):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise celery_module.CeleryRetry("temporary failure")
            return "completed"

    ExampleTask.bind(celery_module.celery_app)
    task = ExampleTask()

    def run_coroutine(coro):
        return asyncio.run(coro)

    with (
        patch.object(
            __import__("app.services.durable_jobs", fromlist=["claim_dispatch_execution"]),
            "claim_dispatch_execution",
            new=AsyncMock(side_effect=["first-token", "second-token"]),
        ),
        patch(
            "app.services.durable_jobs.renew_dispatch_execution",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "app.services.durable_jobs.mark_dispatch_finished",
            new=AsyncMock(return_value=True),
        ) as finish,
        patch("app.tasks.document_tasks.run_async", side_effect=run_coroutine),
    ):
        task.push_request(id="outbox-retry-id", headers=headers)
        try:
            with pytest.raises(celery_module.CeleryRetry):
                task()
        finally:
            task.pop_request()
        task.push_request(id="outbox-retry-id", headers=headers)
        try:
            result = task()
        finally:
            task.pop_request()

    assert result == "completed"
    assert finish.await_count == 2
    retry_call, completed_call = finish.await_args_list
    assert retry_call.kwargs["success"] is False
    assert retry_call.kwargs["retrying"] is True
    assert completed_call.kwargs["success"] is True


def test_durable_terminal_failure_is_recorded_only_by_current_execution():
    from app.tasks.celery_app import DurableDispatchTask

    headers = {
        "durable_outbox": True,
        "durable_college_id": str(uuid.uuid4()),
    }

    class ExampleTask(DurableDispatchTask):
        def run(self):
            raise ValueError("permanent failure")

    ExampleTask.bind(importlib.import_module("app.tasks.celery_app").celery_app)
    task = ExampleTask()

    def run_coroutine(coro):
        return asyncio.run(coro)

    with (
        patch(
            "app.services.durable_jobs.claim_dispatch_execution",
            new=AsyncMock(return_value="execution-token"),
        ),
        patch(
            "app.services.durable_jobs.renew_dispatch_execution",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "app.services.durable_jobs.mark_dispatch_finished",
            new=AsyncMock(return_value=True),
        ) as finish,
        patch("app.tasks.document_tasks.run_async", side_effect=run_coroutine),
    ):
        task.push_request(id="outbox-failed-id", headers=headers)
        try:
            with pytest.raises(ValueError, match="permanent failure"):
                task()
        finally:
            task.pop_request()

    finish.assert_awaited_once()
    assert finish.await_args.kwargs["success"] is False
    assert finish.await_args.kwargs["error"] == "ValueError"


def test_outbox_renewal_loss_cancels_async_work_before_success(monkeypatch):
    from app.services import durable_jobs
    celery_module = importlib.import_module("app.tasks.celery_app")
    from app.tasks.celery_app import DurableDispatchTask
    from app.tasks.document_tasks import run_async

    started = threading.Event()
    cancelled = threading.Event()
    completed = threading.Event()
    headers = {
        "durable_outbox": True,
        "durable_college_id": str(uuid.uuid4()),
    }

    async def business_work():
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        completed.set()

    class ExampleTask(DurableDispatchTask):
        request = SimpleNamespace(id="durable-task-id", headers=headers)

        def run(self):
            return run_async(business_work())

    ExampleTask.bind(celery_module.celery_app)
    monkeypatch.setattr(celery_module, "OUTBOX_RENEW_SECONDS", 0.01)
    with patch.object(durable_jobs, "claim_dispatch_execution", new=AsyncMock(return_value="token")), \
         patch.object(durable_jobs, "renew_dispatch_execution", new=AsyncMock(return_value=False)), \
         patch.object(durable_jobs, "mark_dispatch_finished", new=AsyncMock(return_value=True)) as finish:
        with pytest.raises(RuntimeError, match="lease ownership was lost"):
            ExampleTask()()

    assert started.wait(1)
    assert cancelled.wait(1)
    assert not completed.is_set()
    finish.assert_not_awaited()


@pytest.mark.asyncio
async def test_lease_renewal_is_tenant_scoped_and_ownership_checked():
    from app.services import durable_jobs
    college_id, job_id = uuid.uuid4(), uuid.uuid4()
    session, calls = _Session(rowcount=1), []
    with patch.object(durable_jobs, "tenant_session", _tenant_session_factory(session, calls)):
        renewed = await durable_jobs.renew_job_lease("documents", job_id, college_id, "token-a")
    assert renewed is True
    assert calls[0][0] == college_id
    sql, params = session.statements[0]
    assert "lease_owner=:token" in sql
    assert params["token"] == "token-a"
    assert durable_jobs.LEASE_SECONDS == 60
    assert durable_jobs.LEASE_RENEW_SECONDS == 20


@pytest.mark.asyncio
async def test_stale_fencing_token_cannot_release_or_complete_lease():
    from app.services import durable_jobs
    college_id, job_id = uuid.uuid4(), uuid.uuid4()
    session, calls = _Session(rowcount=0), []
    with patch.object(durable_jobs, "tenant_session", _tenant_session_factory(session, calls)):
        released = await durable_jobs.release_crawl_lease(job_id, college_id, "stale-token")
    assert released is False
    assert calls[0][0] == college_id
    assert "lease_owner=:token" in session.statements[0][0]


@pytest.mark.asyncio
async def test_expired_lease_claim_is_atomic_and_tenant_bound():
    from app.services import durable_jobs
    college_id, job_id = uuid.uuid4(), uuid.uuid4()
    session, calls = _Session(scalar="new-token"), []
    with patch.object(durable_jobs, "tenant_session", _tenant_session_factory(session, calls)):
        token = await durable_jobs.claim_crawl_job(job_id, college_id)
    sql, params = session.statements[0]
    assert token
    assert calls[0][0] == college_id
    assert "lease_expires_at < NOW()" in sql
    assert "college_id = :college_id" in sql
    assert params["college_id"] == str(college_id)


def test_pdf_retry_does_not_mark_document_failed_before_retry():
    from app.tasks.document_tasks import document_service, process_pdf_document_task

    document_id, college_id = uuid.uuid4(), uuid.uuid4()
    class RetryScheduled(Exception):
        pass

    async def fail_processing(**_):
        raise RuntimeError("temporary")

    with patch("app.tasks.document_tasks.run_async", side_effect=asyncio.run), \
         patch("app.tasks.document_tasks.settings.ENVIRONMENT", "test"), \
         patch("app.tasks.document_tasks._run_mark_failed_sync") as mark_failed, \
         patch.object(document_service, "execute_document_processing", side_effect=fail_processing), \
         patch.object(process_pdf_document_task, "retry", side_effect=RetryScheduled):
        with pytest.raises(RetryScheduled):
            process_pdf_document_task.run(str(document_id), str(college_id))
    mark_failed.assert_not_called()


def test_pdf_terminal_failure_is_still_marked_failed():
    from app.tasks.document_tasks import document_service, process_pdf_document_task
    document_id, college_id = uuid.uuid4(), uuid.uuid4()
    process_pdf_document_task.push_request(retries=2)

    async def fail_processing(**_):
        raise RuntimeError("permanent")

    try:
        with patch("app.tasks.document_tasks.run_async", side_effect=asyncio.run), \
             patch("app.tasks.document_tasks.settings.ENVIRONMENT", "test"), \
             patch("app.tasks.document_tasks._run_mark_failed_sync") as mark_failed, \
             patch.object(document_service, "execute_document_processing", side_effect=fail_processing):
            with pytest.raises(RuntimeError, match="permanent"):
                process_pdf_document_task.run(str(document_id), str(college_id))
    finally:
        process_pdf_document_task.pop_request()
    assert mark_failed.call_args.args[:2] == (document_id, college_id)


def test_worker_child_crash_reports_unhealthy_not_sleeping(monkeypatch):
    from app import worker_service
    monkeypatch.setattr(worker_service.settings, "SEPARATE_WORKER_ENABLED", True)
    monkeypatch.setattr(worker_service, "_process_status", lambda: "EXITED")
    assert worker_service._worker_state({"worker_status": "SLEEPING", "redis": "CONNECTED"}) == "UNHEALTHY"


@pytest.mark.asyncio
async def test_worker_supervisor_restarts_exited_child(monkeypatch):
    from app import worker_service
    monkeypatch.setattr(worker_service, "_shutdown_requested", False)
    monkeypatch.setattr(worker_service, "_process_lock", asyncio.Lock())
    monkeypatch.setattr(worker_service, "_process_status", MagicMock(return_value="EXITED"))
    started = MagicMock()

    async def stop_after_restart(delay):
        assert delay == 1
        worker_service._shutdown_requested = True

    def start_then_stop():
        worker_service._shutdown_requested = True

    async def record_backoff(delay):
        assert delay == 1

    started.side_effect = start_then_stop
    with patch.object(worker_service, "_start_worker", started), \
         patch.object(worker_service.asyncio, "sleep", side_effect=record_backoff):
        await worker_service._supervise_worker()
    started.assert_called_once()
    monkeypatch.setattr(worker_service, "_shutdown_requested", False)


@pytest.mark.asyncio
async def test_worker_supervisor_restarts_running_child_without_heartbeat(monkeypatch):
    from app import worker_service

    states = iter(["RUNNING", "RUNNING", "STOPPED", "STOPPED", "RUNNING"])
    monkeypatch.setattr(worker_service, "_shutdown_requested", False)
    monkeypatch.setattr(worker_service, "_process_lock", asyncio.Lock())
    monkeypatch.setattr(worker_service, "_process_status", lambda: next(states))
    monkeypatch.setattr(worker_service, "_worker_state", lambda _health: "UNHEALTHY")
    stop = MagicMock()
    start = MagicMock()

    async def direct_to_thread(function, *args, **kwargs):
        return function(*args, **kwargs)

    async def stop_after_start(_delay):
        if start.called:
            worker_service._shutdown_requested = True

    start.side_effect = lambda: setattr(worker_service, "_shutdown_requested", True)
    with (
        patch.object(worker_service, "_stop_worker", stop),
        patch.object(worker_service, "_start_worker", start),
        patch.object(worker_service, "get_celery_health", return_value={"redis": "CONNECTED"}),
        patch.object(worker_service.asyncio, "to_thread", side_effect=direct_to_thread),
        patch.object(worker_service.asyncio, "sleep", side_effect=stop_after_start),
    ):
        await worker_service._supervise_worker()

    stop.assert_called_once()
    start.assert_called_once()
    monkeypatch.setattr(worker_service, "_shutdown_requested", False)


def test_graceful_shutdown_waits_before_forced_kill(monkeypatch):
    from app import worker_service
    process = MagicMock()
    process.poll.return_value = None
    process.wait.return_value = 0
    monkeypatch.setattr(worker_service, "_worker_process", process)
    monkeypatch.setattr(worker_service, "_process_lock", asyncio.Lock())
    worker_service._stop_worker()
    process.terminate.assert_called_once()
    process.kill.assert_not_called()


def test_supervisor_starts_only_one_celery_beat_child(monkeypatch):
    from app import worker_service
    process = MagicMock()
    process.poll.return_value = None
    launch = MagicMock(return_value=process)
    monkeypatch.setattr(worker_service, "_worker_process", None)
    monkeypatch.setattr(worker_service, "ProcessTreeGuard", lambda _process: MagicMock())
    with patch.object(worker_service.subprocess, "Popen", launch):
        assert worker_service._start_worker() is True
        assert worker_service._start_worker() is False
    launch.assert_called_once()
    command = launch.call_args.args[0]
    assert command.count("--beat") == 1
    assert "--schedule=/app/celerybeat/celerybeat-schedule" in command
    assert "--queues=celery,crawlers,documents" in command


def test_beat_schedule_initializes_in_a_writable_location(tmp_path):
    from celery.beat import PersistentScheduler
    from app.tasks.celery_app import celery_app

    schedule_file = tmp_path / "celerybeat-schedule"
    scheduler = PersistentScheduler(
        app=celery_app,
        schedule_filename=str(schedule_file),
    )
    try:
        scheduler.setup_schedule()
        assert schedule_file.exists()
        assert "daily-website-reindex-check" in scheduler.schedule
    finally:
        scheduler.close()


def test_worker_subscribes_to_every_configured_task_route():
    from app.tasks.celery_app import celery_app

    subscribed = {"celery", "crawlers", "documents"}
    routes = celery_app.conf.task_routes
    assert routes["app.tasks.crawler_tasks.*"]["queue"] in subscribed
    assert routes["app.tasks.document_tasks.*"]["queue"] in subscribed


def test_worker_http_server_uses_configured_host_and_port(monkeypatch):
    from app import worker_service

    host = "0.0.0.0"
    port = 8123
    monkeypatch.setattr(worker_service.settings, "WORKER_HTTP_HOST", host)
    monkeypatch.setattr(worker_service.settings, "WORKER_HTTP_PORT", port)

    with patch("uvicorn.run") as run:
        worker_service.main()

    run.assert_called_once_with(worker_service.app, host=host, port=port)


def test_render_worker_uses_render_port_and_matching_health_paths():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    render = (root / "render.yaml").read_text(encoding="utf-8")
    dockerfile = (root / "backend" / "Dockerfile").read_text(encoding="utf-8")
    config = (root / "backend" / "app" / "worker_service.py").read_text(encoding="utf-8")
    assert "healthCheckPath: /health" in render
    assert "WORKER_HTTP_PORT" not in render
    assert "${PORT:-8000}" in dockerfile
    assert "ENV WORKER_HTTP_HOST=0.0.0.0" in dockerfile
    assert "mkdir -p /app/celerybeat && chown appuser:appgroup /app/celerybeat" in dockerfile
    assert "port=settings.WORKER_HTTP_PORT" in config
    assert "host=settings.WORKER_HTTP_HOST" in config


def test_worker_health_processing_state_uses_active_task_evidence(monkeypatch):
    from app import worker_service
    monkeypatch.setattr(worker_service.settings, "SEPARATE_WORKER_ENABLED", True)
    monkeypatch.setattr(worker_service, "_process_status", lambda: "RUNNING")
    monkeypatch.setattr(worker_service, "_worker_process", SimpleNamespace(pid=1234))
    assert worker_service._worker_state({
        "worker_status": "PROCESSING",
        "worker_ids": ["celery-worker:1234"],
        "active_tasks": 1,
        "redis": "CONNECTED",
    }) == "PROCESSING"


@pytest.mark.parametrize(
    ("health", "started_at", "now", "expected"),
    [
        ({"redis": "CONNECTED", "worker_status": "SLEEPING", "worker_ids": []}, 100, 120, "STARTING"),
        ({"redis": "CONNECTED", "worker_status": "SLEEPING", "worker_ids": []}, 100, 150, "UNHEALTHY"),
        ({"redis": "CONNECTED", "worker_status": "CONNECTED", "worker_ids": ["worker:9999"]}, 100, 150, "UNHEALTHY"),
        ({"redis": "DISCONNECTED", "worker_status": "UNHEALTHY", "worker_ids": []}, 100, 150, "UNHEALTHY"),
        ({"redis": "CONNECTED", "worker_status": "CONNECTED", "worker_ids": ["worker:1234"]}, 100, 150, "CONNECTED"),
    ],
)
def test_worker_readiness_requires_managed_child_heartbeat(
    monkeypatch, health, started_at, now, expected
):
    from app import worker_service

    monkeypatch.setattr(worker_service.settings, "SEPARATE_WORKER_ENABLED", True)
    monkeypatch.setattr(worker_service.settings, "WORKER_STARTUP_GRACE_SECONDS", 45)
    monkeypatch.setattr(worker_service, "_process_status", lambda: "RUNNING")
    monkeypatch.setattr(worker_service, "_worker_process", SimpleNamespace(pid=1234))
    monkeypatch.setattr(worker_service, "_worker_started_at", started_at)

    assert worker_service._worker_state(health, now=now) == expected


def test_worker_readiness_treats_intentional_sleep_as_sleeping(monkeypatch):
    from app import worker_service

    monkeypatch.setattr(worker_service.settings, "SEPARATE_WORKER_ENABLED", True)
    monkeypatch.setattr(worker_service, "_process_status", lambda: "STOPPED")
    assert worker_service._worker_state({"redis": "CONNECTED"}) == "SLEEPING"


def test_celery_health_counts_live_task_execution_evidence(monkeypatch):
    from app.core.config import settings
    from app.tasks import worker_health
    monkeypatch.setattr(settings, "SEPARATE_WORKER_ENABLED", True)
    client = MagicMock()
    client.ping.return_value = True
    client.smembers.return_value = {b"worker:123"}
    client.ttl.return_value = 10
    client.zcard.return_value = 1
    monkeypatch.setattr(worker_health.redis.Redis, "from_url", MagicMock(return_value=client))

    health = worker_health.get_celery_health()

    assert health["active_tasks"] == 1
    assert health["worker_status"] == "PROCESSING"
    client.zcard.assert_called_once_with(worker_health.ACTIVE_TASKS_KEY)


def test_single_beat_heartbeat_callback_does_not_start_twice(monkeypatch):
    from app.tasks import worker_health
    thread = MagicMock()
    thread.is_alive.return_value = True
    monkeypatch.setattr(worker_health, "_beat_thread", thread)
    start = MagicMock()
    with patch.object(worker_health.threading, "Thread") as thread_factory:
        worker_health.on_beat_init()
    thread_factory.assert_not_called()
