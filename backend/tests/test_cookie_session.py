"""Cookie transport and CSRF regression coverage (no external services)."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from starlette.responses import Response

from app.main import app
from app.api.v1.auth import _set_session_cookies
from app.core.config import settings
from app.database.session import get_db
from app.schemas.auth import TokenResponse
from app.services.auth_service import AuthService


def test_session_tokens_are_httponly_cookies_and_omitted_from_json_model():
    tokens = TokenResponse(
        access_token="access-secret",
        refresh_token="refresh-secret",
        expires_in_minutes=30,
        user_id=uuid.uuid4(),
        email="user@example.test",
        full_name="Test User",
        role="STUDENT",
        is_verified=True,
    )
    response = Response()
    _set_session_cookies(response, tokens)

    cookie_headers = response.headers.getlist("set-cookie")
    access_cookie = next(value for value in cookie_headers if value.startswith("access_token="))
    refresh_cookie = next(value for value in cookie_headers if value.startswith("refresh_token="))
    csrf_cookie = next(value for value in cookie_headers if value.startswith("csrf_token="))
    assert "httponly" in access_cookie.lower()
    assert "httponly" in refresh_cookie.lower()
    assert "httponly" not in csrf_cookie.lower()
    assert "path=/" in access_cookie.lower()
    assert f"path={settings.API_V1_PREFIX}/auth" in refresh_cookie.lower()
    assert "path=/" in csrf_cookie.lower()
    assert "domain=" not in access_cookie.lower()
    assert "domain=" not in refresh_cookie.lower()
    assert "domain=" not in csrf_cookie.lower()
    assert "samesite=lax" in csrf_cookie.lower()
    assert response.headers.get("X-CSRF-Token")
    assert response.headers.get("Cache-Control") == "no-store"
    assert tokens.access_token is None
    assert tokens.refresh_token is None


def test_production_session_cookies_are_secure_and_host_only(monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    tokens = TokenResponse(
        access_token="access-secret",
        refresh_token="refresh-secret",
        expires_in_minutes=30,
        user_id=uuid.uuid4(),
        email="user@example.test",
        full_name="Test User",
        role="STUDENT",
        is_verified=True,
    )
    response = Response()

    _set_session_cookies(response, tokens)

    for cookie in response.headers.getlist("set-cookie"):
        assert "secure" in cookie.lower()
        assert "samesite=none" in cookie.lower()
        assert "domain=" not in cookie.lower()


@pytest.mark.parametrize(
    ("cookies", "headers"),
    [
        ({"access_token": "session"}, {"Origin": "http://localhost:3001", "X-CSRF-Token": "expected"}),
        ({"access_token": "session", "csrf_token": "expected"}, {"Origin": "http://localhost:3001"}),
        (
            {"access_token": "session", "csrf_token": "expected"},
            {"Origin": "http://localhost:3001", "X-CSRF-Token": "different"},
        ),
        (
            {"access_token": "session", "csrf_token": "expected"},
            {"Origin": "https://attacker.invalid", "X-CSRF-Token": "expected"},
        ),
    ],
)
def test_cookie_authenticated_mutation_rejects_invalid_csrf_or_origin(cookies, headers):
    client = TestClient(app)
    response = client.post("/api/v1/auth/logout", cookies=cookies, headers=headers)
    assert response.status_code == 403
    assert response.json() == {"detail": "CSRF validation failed."}


def test_cookie_authenticated_logout_clears_session_cookies():
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/logout",
        cookies={"access_token": "session", "csrf_token": "expected"},
        headers={"Origin": settings.BACKEND_CORS_ORIGINS[0], "X-CSRF-Token": "expected"},
    )
    assert response.status_code == 200, response.text
    cookie_headers = response.headers.get_list("set-cookie")
    assert any("access_token" in value.lower() and "max-age=0" in value.lower() for value in cookie_headers)
    assert any("refresh_token" in value.lower() and "max-age=0" in value.lower() for value in cookie_headers)


def test_csrf_bootstrap_sets_readable_api_host_cookie_for_allowed_frontend():
    client = TestClient(app)
    origin = settings.BACKEND_CORS_ORIGINS[0]

    response = client.get("/api/v1/auth/csrf", headers={"Origin": origin})

    assert response.status_code == 204
    csrf = response.headers["X-CSRF-Token"]
    csrf_cookie = next(value for value in response.headers.get_list("set-cookie") if value.startswith("csrf_token="))
    assert csrf_cookie.split(";", 1)[0] == f"csrf_token={csrf}"
    assert "httponly" not in csrf_cookie.lower()
    assert "path=/" in csrf_cookie.lower()
    assert "domain=" not in csrf_cookie.lower()
    assert response.headers["Cache-Control"] == "no-store"

    reused = client.get("/api/v1/auth/csrf", headers={"Origin": origin})
    assert reused.headers["X-CSRF-Token"] == csrf


def test_csrf_bootstrap_rejects_untrusted_origin():
    response = TestClient(app).get(
        "/api/v1/auth/csrf",
        headers={"Origin": "https://attacker.invalid"},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("role", ["STUDENT", "COLLEGE_ADMIN"])
def test_login_accepts_stale_session_cookies_from_allowed_frontends(monkeypatch, role):
    async def override_get_db():
        yield object()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(
        "app.middleware.rate_limit._redis_client_for_request",
        lambda _request: SimpleNamespace(eval=AsyncMock(return_value=[1, 0])),
    )
    token_response = TokenResponse(
        access_token="new-access",
        refresh_token="new-refresh",
        expires_in_minutes=30,
        user_id=uuid.uuid4(),
        email="user@example.test",
        full_name="Test User",
        role=role,
        is_verified=True,
    )
    monkeypatch.setattr(AuthService, "authenticate", AsyncMock(return_value=token_response))

    try:
        response = TestClient(app).post(
            "/api/v1/auth/login",
            json={"email": "user@example.com", "password": "not-logged"},
            cookies={
                "access_token": "expired-access",
                "refresh_token": "expired-refresh",
                "csrf_token": "a" * 43,
            },
            headers={"Origin": settings.BACKEND_CORS_ORIGINS[0]},
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

    assert response.status_code == 200, response.text
    assert response.headers.get("X-CSRF-Token") == "a" * 43
    assert response.json()["data"]["access_token"] is None
    assert response.json()["data"]["refresh_token"] is None
    assert any(value.startswith("access_token=") for value in response.headers.get_list("set-cookie"))
    assert any(value.startswith("refresh_token=") for value in response.headers.get_list("set-cookie"))


def test_registration_with_stale_session_cookie_requires_allowed_origin():
    response = TestClient(app).post(
        "/api/v1/auth/register",
        json={
            "email": "new-user@example.test",
            "password": "valid-example-password",
            "full_name": "New User",
        },
        cookies={"access_token": "expired-access", "refresh_token": "expired-refresh"},
        headers={"Origin": "https://attacker.invalid"},
    )
    assert response.status_code == 403


@pytest.mark.parametrize("endpoint", ["/api/v1/auth/login", "/api/v1/auth/register"])
def test_authentication_start_rejects_untrusted_origin_without_session(endpoint):
    response = TestClient(app).post(
        endpoint,
        json={
            "email": "new-user@example.com",
            "password": "valid-example-password",
            "full_name": "New User",
        },
        headers={"Origin": "https://attacker.invalid"},
    )
    assert response.status_code == 403


def test_registration_with_stale_session_cookie_succeeds_for_allowed_origin(monkeypatch):
    async def override_get_db():
        yield object()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(
        "app.middleware.rate_limit._redis_client_for_request",
        lambda _request: SimpleNamespace(eval=AsyncMock(return_value=[1, 0])),
    )
    user = SimpleNamespace(
        id=uuid.uuid4(),
        email="new-user@example.com",
        role="STUDENT",
        verification_token=None,
    )
    monkeypatch.setattr(AuthService, "register", AsyncMock(return_value=(user, None)))

    try:
        response = TestClient(app).post(
            "/api/v1/auth/register",
            json={
                "email": user.email,
                "password": "valid-example-password",
                "full_name": "New User",
            },
            cookies={"access_token": "expired-access", "refresh_token": "expired-refresh"},
            headers={"Origin": settings.BACKEND_CORS_ORIGINS[0]},
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

    assert response.status_code == 201, response.text


def test_refresh_remains_csrf_protected_and_valid_pair_reaches_endpoint(monkeypatch):
    async def override_get_db():
        yield object()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        origin = settings.BACKEND_CORS_ORIGINS[0]
        rejected = client.post(
            "/api/v1/auth/refresh",
            cookies={"refresh_token": "stale", "csrf_token": "expected"},
            headers={"Origin": origin},
        )
        accepted_by_guard = client.post(
            "/api/v1/auth/refresh",
            cookies={"refresh_token": "stale", "csrf_token": "expected"},
            headers={"Origin": origin, "X-CSRF-Token": "expected"},
        )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

    assert rejected.status_code == 403
    assert accepted_by_guard.status_code == 401


@pytest.mark.parametrize("endpoint", ["/api/v1/auth/refresh", "/api/v1/auth/logout"])
def test_refresh_and_logout_require_csrf_even_without_session_cookies(endpoint):
    response = TestClient(app).post(
        endpoint,
        headers={"Origin": settings.BACKEND_CORS_ORIGINS[0]},
    )
    assert response.status_code == 403

