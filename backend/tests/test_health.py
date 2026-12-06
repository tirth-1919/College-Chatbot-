"""Backend Health & FastAPI Startup Unit Tests."""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from httpx import AsyncClient, ASGITransport
from starlette.requests import Request
from app.core.config import settings
from app.database.session import get_db
from app.main import app, global_exception_handler


@pytest.mark.asyncio
async def test_root_endpoint():
    """Verify that the root endpoint returns 200 OK with documentation links."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/")
        assert response.status_code == 200
        data = response.json()
        assert "documentation" in data
        assert "health_check" in data


@pytest.mark.asyncio
async def test_root_head_endpoint_returns_empty_success_response():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.head("/")

    assert response.status_code == 200
    assert response.content == b""


@pytest.mark.asyncio
async def test_health_endpoint():
    """Verify that the health check endpoint returns JSON with database status."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/health")
        assert response.status_code == 200
        data = response.json()
        assert "status" in data
        assert "database_connected" in data
        assert "version" in data


@pytest.mark.asyncio
async def test_unhandled_error_includes_cors_for_allowed_origin():
    origin = settings.BACKEND_CORS_ORIGINS[0]
    request = Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/auth/login",
            "raw_path": b"/api/v1/auth/login",
            "query_string": b"",
            "headers": [(b"origin", origin.encode("latin-1"))],
            "client": ("127.0.0.1", 12345),
            "server": ("127.0.0.1", 8000),
        }
    )

    response = await global_exception_handler(request, RuntimeError("database unavailable"))

    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"


@pytest.mark.asyncio
async def test_readiness_worker_false_when_no_workers_respond():
    """Celery ping returns {} (empty dict) → worker: false in readiness response."""
    mock_celery = MagicMock()
    # ping() returning an empty dict means no workers replied.
    mock_celery.control.ping.return_value = {}

    with (
        patch("redis.asyncio.from_url") as mock_redis_factory,
        patch("app.api.v1.health.celery_app", mock_celery, create=True),
        patch("app.tasks.celery_app.celery_app", mock_celery),
    ):
        mock_redis_instance = MagicMock()
        mock_redis_instance.ping = pytest.approx  # replaced below
        # Make the async ping return True so redis check passes.
        import asyncio

        async def _fake_ping():
            return True

        async def _fake_aclose():
            return None

        async def _fake_smembers(_key):
            return set()

        async def _fake_mget(_keys):
            return []

        mock_redis_instance.ping = _fake_ping
        mock_redis_instance.aclose = _fake_aclose
        mock_redis_instance.smembers = _fake_smembers
        mock_redis_instance.mget = _fake_mget
        mock_redis_factory.return_value = mock_redis_instance

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/health/ready")

        data = response.json()
        assert "checks" in data
        # An empty ping response means no live worker → must be false.
        assert data["checks"]["worker"] is False
        assert response.status_code == 503
        assert data["status"] == "not_ready"


@pytest.mark.asyncio
async def test_readiness_worker_true_when_worker_responds(monkeypatch):
    """Celery ping returns a non-empty dict → worker: true in readiness response."""
    monkeypatch.setattr(settings, "CELERY_WORKERS_ENABLED", True)
    monkeypatch.setattr(settings, "SEPARATE_WORKER_ENABLED", True)
    mock_celery = MagicMock()
    # ping() returning a dict with at least one entry means a worker replied.
    mock_celery.control.ping.return_value = {"celery@worker1": {"ok": "pong"}}

    mock_session = MagicMock()
    mock_session.execute = AsyncMock(return_value=MagicMock(scalar=MagicMock(return_value=1)))

    async def override_get_db():
        yield mock_session

    previous_db_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    with (
        patch("redis.asyncio.from_url") as mock_redis_factory,
        patch("app.tasks.celery_app.celery_app", mock_celery),
        patch("app.api.v1.health.document_storage_service.check_health", return_value=True),
    ):
        async def _fake_ping():
            return True

        async def _fake_aclose():
            return None

        async def _fake_smembers(_key):
            return {b"test-worker:1234"}

        async def _fake_mget(keys):
            return [b"1234" for _ in keys]

        async def _fake_zcard(_key):
            return 0

        async def _fake_zremrangebyscore(_key, _minimum, _maximum):
            return 0

        mock_redis_instance = MagicMock()
        mock_redis_instance.ping = _fake_ping
        mock_redis_instance.aclose = _fake_aclose
        mock_redis_instance.smembers = _fake_smembers
        mock_redis_instance.mget = _fake_mget
        mock_redis_instance.zcard = _fake_zcard
        mock_redis_instance.zremrangebyscore = _fake_zremrangebyscore
        mock_redis_factory.return_value = mock_redis_instance

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/v1/health/ready")
        finally:
            if previous_db_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous_db_override

        data = response.json()
        assert "checks" in data
        # A worker replied → must be true.
        assert data["checks"]["worker"] is True
        assert response.status_code == 200
        assert data["status"] == "ready"


@pytest.mark.asyncio
async def test_readiness_prunes_expired_active_tasks_before_reporting_processing(monkeypatch):
    from app.tasks.worker_health import ACTIVE_TASKS_KEY, ACTIVE_TASK_TTL_SECONDS

    monkeypatch.setattr(settings, "SEPARATE_WORKER_ENABLED", True)
    mock_session = MagicMock()
    mock_session.execute = AsyncMock(return_value=MagicMock(scalar=MagicMock(return_value=1)))

    async def override_get_db():
        yield mock_session

    previous_db_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    client = MagicMock()
    client.ping = AsyncMock(return_value=True)
    client.aclose = AsyncMock()
    client.smembers = AsyncMock(return_value={b"worker:1234"})
    client.mget = AsyncMock(return_value=[b"1234"])
    client.zremrangebyscore = AsyncMock(return_value=1)
    client.zcard = AsyncMock(return_value=0)
    client.ttl = AsyncMock(return_value=1)
    with (
        patch("redis.asyncio.from_url", return_value=client),
        patch("app.api.v1.health.document_storage_service.check_health", return_value=True),
    ):
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
                response = await http.get("/api/v1/health/ready")
        finally:
            if previous_db_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous_db_override

    assert response.status_code == 200
    assert response.json()["checks"]["worker_status"] == "CONNECTED"
    client.zremrangebyscore.assert_awaited_once()
    key, minimum, maximum = client.zremrangebyscore.await_args.args
    assert key == ACTIVE_TASKS_KEY
    assert minimum == 0
    assert maximum < __import__("time").time() - ACTIVE_TASK_TTL_SECONDS + 1


@pytest.mark.asyncio
async def test_readiness_reports_storage_unavailable_instead_of_hardcoding_ready():
    with patch("app.api.v1.health.document_storage_service.check_health", return_value=False), patch(
        "redis.asyncio.from_url"
    ) as mock_redis_factory:
        mock_redis_instance = MagicMock()

        async def _fake_ping():
            return True

        async def _fake_aclose():
            return None

        async def _fake_smembers(_key):
            return set()

        mock_redis_instance.ping = _fake_ping
        mock_redis_instance.aclose = _fake_aclose
        mock_redis_instance.smembers = _fake_smembers
        mock_redis_factory.return_value = mock_redis_instance
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["storage"] is False


@pytest.mark.asyncio
async def test_readiness_allows_workerless_mode_when_core_dependencies_are_ready(monkeypatch):
    monkeypatch.setattr(settings, "CELERY_WORKERS_ENABLED", False)
    monkeypatch.setattr(settings, "SEPARATE_WORKER_ENABLED", False)
    mock_session = MagicMock()
    mock_session.execute = AsyncMock(return_value=MagicMock(scalar=MagicMock(return_value=1)))

    async def override_get_db():
        yield mock_session

    previous_db_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    with (
        patch("redis.asyncio.from_url") as mock_redis_factory,
        patch("app.api.v1.health.document_storage_service.check_health", return_value=True),
    ):
        async def _fake_ping():
            return True

        async def _fake_aclose():
            return None

        mock_redis_instance = MagicMock()
        mock_redis_instance.ping = _fake_ping
        mock_redis_instance.aclose = _fake_aclose
        mock_redis_factory.return_value = mock_redis_instance

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/v1/health/ready")
        finally:
            if previous_db_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous_db_override

    data = response.json()
    assert response.status_code == 200
    assert data["status"] == "ready"
    assert data["checks"]["background_workers_enabled"] is False
    assert data["checks"]["worker"] is False

