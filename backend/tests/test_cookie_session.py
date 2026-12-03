"""Cookie transport and CSRF regression coverage (no external services)."""

from fastapi.testclient import TestClient
from starlette.responses import Response

from app.main import app
from app.api.v1.auth import _set_session_cookies
from app.schemas.auth import TokenResponse
import uuid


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
    assert "httponly" in access_cookie.lower()
    assert "httponly" in refresh_cookie.lower()
    assert response.headers.get("X-CSRF-Token")
    assert tokens.access_token is None
    assert tokens.refresh_token is None


def test_cookie_authenticated_mutation_requires_csrf_and_allowed_origin():
    client = TestClient(app)
    rejected = client.post(
        "/api/v1/auth/logout",
        cookies={"access_token": "session", "csrf_token": "expected"},
        headers={"Origin": "https://attacker.invalid", "X-CSRF-Token": "expected"},
    )
    assert rejected.status_code == 403

    missing_header = client.post(
        "/api/v1/auth/logout",
        cookies={"access_token": "session", "csrf_token": "expected"},
        headers={"Origin": "http://localhost:3001"},
    )
    assert missing_header.status_code == 403

    refresh_only = client.post(
        "/api/v1/auth/logout",
        cookies={"refresh_token": "session", "csrf_token": "expected"},
        headers={"Origin": "https://attacker.invalid", "X-CSRF-Token": "expected"},
    )
    assert refresh_only.status_code == 403


def test_cookie_authenticated_logout_clears_session_cookies():
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/logout",
        cookies={"access_token": "session", "csrf_token": "expected"},
        headers={"Origin": "http://localhost:3001", "X-CSRF-Token": "expected"},
    )
    assert response.status_code == 200
    cookie_headers = response.headers.get_list("set-cookie")
    assert any("access_token" in value.lower() and "max-age=0" in value.lower() for value in cookie_headers)
    assert any("refresh_token" in value.lower() and "max-age=0" in value.lower() for value in cookie_headers)

