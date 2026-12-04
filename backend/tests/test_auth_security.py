"""Authentication & Password Security Automated Unit Tests."""

import time
import uuid
import pytest
import jwt as pyjwt
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi import HTTPException
from app.security.password import hash_password, verify_password
from app.security.jwt import create_access_token, decode_token
from app.core.config import settings
from app.middleware.rate_limit import InMemoryRateLimiter, rate_limit
from app.middleware.rate_limit import get_client_ip
from datetime import timedelta


def test_password_hashing_and_salting():
    """Verifies that bcrypt produces secure, unique salted hashes and verifies accurately."""
    pwd = "SecureStudentPass@2026"
    hash1 = hash_password(pwd)
    hash2 = hash_password(pwd)

    # Different salts must yield different hash strings
    assert hash1 != hash2
    assert hash1.startswith("$2b$") or hash1.startswith("$2a$")

    # Correct password verifies
    assert verify_password(pwd, hash1) is True
    assert verify_password(pwd, hash2) is True

    # Incorrect password fails
    assert verify_password("WrongPassword@123", hash1) is False
    assert verify_password("", hash1) is False


def test_jwt_generation_and_claims():
    """Verifies JWT access token generation, role preservation, and claim extraction."""
    user_id = str(uuid.uuid4())
    college_id = str(uuid.uuid4())
    role = "COLLEGE_ADMIN"

    token = create_access_token(
        subject=user_id,
        role=role,
        college_id=college_id,
        additional_claims={"email": "dean@campus.edu", "full_name": "Dean Sharma"},
    )

    payload = decode_token(token)
    assert payload is not None
    assert payload["sub"] == user_id
    assert payload["role"] == role
    assert payload["college_id"] == college_id
    assert payload["email"] == "dean@campus.edu"
    assert "exp" in payload
    assert "iat" in payload


def test_jwt_decodes_token_issued_by_python_jose(monkeypatch):
    legacy_key = "phase13-python-jose-legacy-test-key-000000000000000000000000000000000000"
    legacy_token = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
        "eyJzdWIiOiJsZWdhY3ktdGVzdC11c2VyIiwicm9sZSI6IkNPTExFR0VfQURNSU4iLCJjb2xsZWdlX2lkIjoibGVnYWN5LXRlc3QtY29sbGVnZSIsInRva2VuX3R5cGUiOiJhY2Nlc3MiLCJleHAiOjQxMDI0NDQ4MDAsImlhdCI6MTcwMDAwMDAwMCwianRpIjoibGVnYWN5LXRlc3QtanRpIiwiZW1haWwiOiJsZWdhY3lAZXhhbXBsZS5pbnZhbGlkIn0."
        "STNA1LHOJray8zrr-QLz1P1Rl2oQpNHXLi8KyuUNYE8"
    )
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", legacy_key)
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")

    payload = decode_token(legacy_token)

    assert payload is not None
    assert payload["sub"] == "legacy-test-user"
    assert payload["role"] == "COLLEGE_ADMIN"
    assert payload["college_id"] == "legacy-test-college"
    assert payload["token_type"] == "access"
    assert payload["jti"] == "legacy-test-jti"


def test_jwt_rejects_algorithm_outside_configured_allowlist(monkeypatch):
    test_key = "phase13-pyjwt-unsupported-algorithm-test-key-000000000000000000000000000000000000"
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", test_key)
    monkeypatch.setattr(settings, "JWT_ALGORITHM", "HS256")
    token = pyjwt.encode(
        {"sub": "test-user", "exp": int(time.time()) + 60},
        test_key,
        algorithm="HS512",
    )

    assert decode_token(token) is None


def test_jwt_expiration_handling():
    """Verifies that expired JWT tokens are rejected cleanly and return None."""
    user_id = str(uuid.uuid4())

    # Create token expired 10 minutes ago
    expired_token = create_access_token(
        subject=user_id,
        role="STUDENT",
        expires_delta=timedelta(minutes=-10),
    )

    payload = decode_token(expired_token)
    assert payload is None, "Expired JWT token must not be accepted"


def test_jwt_tampered_signature():
    """Verifies that tokens with modified payloads or invalid signatures are rejected."""
    user_id = str(uuid.uuid4())
    token = create_access_token(subject=user_id, role="STUDENT")

    parts = token.split(".")
    assert len(parts) == 3

    # Tamper with the payload segment
    tampered_token = f"{parts[0]}.eyJhZG1pbiI6dHJ1ZX0.{parts[2]}"
    assert decode_token(tampered_token) is None

    # Invalid random string
    assert decode_token("invalid.jwt.token") is None


def test_rate_limiter_sliding_window():
    """Verifies the in-memory sliding window rate limiter blocks brute force attempts."""
    limiter = InMemoryRateLimiter()
    client_key = "192.168.1.100:/api/v1/auth/login"
    max_requests = 3
    window_seconds = 2

    # First 3 requests must succeed
    assert limiter.is_allowed(client_key, max_requests, window_seconds) is True
    assert limiter.is_allowed(client_key, max_requests, window_seconds) is True
    assert limiter.is_allowed(client_key, max_requests, window_seconds) is True

    # 4th request within window must be blocked
    assert limiter.is_allowed(client_key, max_requests, window_seconds) is False

    # Different IP is not blocked
    other_client = "192.168.1.101:/api/v1/auth/login"
    assert limiter.is_allowed(other_client, max_requests, window_seconds) is True

    # After window expires, client is allowed again
    time.sleep(2.1)
    assert limiter.is_allowed(client_key, max_requests, window_seconds) is True


@pytest.mark.asyncio
async def test_rate_limit_dependency_uses_shared_redis_and_redacts_client_key():
    redis_client = SimpleNamespace(eval=AsyncMock(return_value=[1, 0]))
    request = SimpleNamespace(
        client=SimpleNamespace(host="192.0.2.10"),
        url=SimpleNamespace(path="/api/v1/chat/message"),
        app=SimpleNamespace(state=SimpleNamespace(rate_limit_redis=redis_client)),
    )

    await rate_limit(max_requests=2, window_seconds=60)(request)

    redis_client.eval.assert_awaited_once()
    args = redis_client.eval.await_args.args
    assert args[1] == 3
    assert "192.0.2.10" not in str(args[2:5])


@pytest.mark.asyncio
async def test_rate_limit_dependency_reports_temporary_block_retry_after():
    redis_client = SimpleNamespace(eval=AsyncMock(return_value=[-1, 300]))
    request = SimpleNamespace(
        client=SimpleNamespace(host="192.0.2.11"),
        url=SimpleNamespace(path="/api/v1/auth/login"),
        app=SimpleNamespace(state=SimpleNamespace(rate_limit_redis=redis_client)),
    )

    with pytest.raises(HTTPException) as error:
        await rate_limit(max_requests=1, window_seconds=10)(request)

    assert error.value.status_code == 429
    assert error.value.headers["Retry-After"] == "300"


@pytest.mark.asyncio
async def test_rate_limit_dependency_fails_closed_when_shared_redis_is_unavailable():
    from redis.exceptions import ConnectionError

    redis_client = SimpleNamespace(eval=AsyncMock(side_effect=ConnectionError("offline")))
    request = SimpleNamespace(
        client=SimpleNamespace(host="192.0.2.12"),
        url=SimpleNamespace(path="/api/v1/auth/login"),
        app=SimpleNamespace(state=SimpleNamespace(rate_limit_redis=redis_client)),
    )

    with pytest.raises(HTTPException) as error:
        await rate_limit(max_requests=1, window_seconds=10)(request)

    assert error.value.status_code == 503
    assert error.value.headers["Retry-After"] == "30"


def test_rate_limit_client_ip_ignores_untrusted_forwarded_header():
    request = type("RequestLike", (), {
        "headers": {"X-Forwarded-For": "198.51.100.20"},
        "client": type("Client", (), {"host": "203.0.113.15"})(),
    })()

    assert get_client_ip(request) == "203.0.113.15"

