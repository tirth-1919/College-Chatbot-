"""Invitation acceptance lifecycle, error-mapping, and cross-college rejection tests."""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from app.api.v1.auth import accept_administrator_invitation
from app.core.config import settings
from app.main import app
from app.middleware.rate_limit import close_rate_limit_redis
from app.models.user import User
from app.repositories.registration_repository import RegistrationRepository
from app.schemas.registration import AcceptInvitationRequest
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    RCTI_COLLEGE_ID,
    assert_disposable_loopback_target,
)


@pytest.mark.asyncio
@pytest.mark.parametrize("sqlstate", ["22023", "42501"])
async def test_accept_invitation_maps_db_validation_and_privilege_errors_without_500(sqlstate):
    session = AsyncMock()
    orig = Exception("<class 'asyncpg.exceptions.InvalidParameterValueError'>: Invitation is invalid, expired, or already used")
    orig.sqlstate = sqlstate
    session.execute.side_effect = DBAPIError("SELECT ...", {}, orig)

    repo = RegistrationRepository(session)
    success, msg, user, college_id, is_existing = await repo.accept_invitation(
        "bad-token",
        "Test Admin",
        "StrongPassword123!",
    )

    assert success is False
    assert msg == "Invitation is invalid, expired, or already used"
    assert user is None
    assert college_id is None
    assert is_existing is False


@pytest.mark.asyncio
async def test_accept_invitation_rejects_cross_college_signed_in_admin():
    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    rcti_id = uuid.UUID(RCTI_COLLEGE_ID)
    signed_in_user = User(
        id=uuid.uuid4(),
        email="ait-admin@example.com",
        hashed_password="unused",
        full_name="AIT Admin",
        role="COLLEGE_ADMIN",
        is_verified=True,
        is_active=True,
    )
    req = AcceptInvitationRequest(
        invitation_token="rcti-token",
        full_name="AIT Admin",
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/auth/accept-invitation",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
            "client": ("127.0.0.1", 1234),
            "scheme": "http",
        }
    )

    with (
        patch.object(
            RegistrationRepository,
            "get_invitation_by_token",
            new=AsyncMock(return_value=SimpleNamespace(college_id=rcti_id, email="ait-admin@example.com")),
        ),
        patch(
            "app.api.v1.auth.MembershipRepository",
        ) as membership_cls,
    ):
        membership_cls.return_value.list_by_user_id = AsyncMock(
            return_value=[SimpleNamespace(college_id=ait_id)]
        )
        with pytest.raises(HTTPException) as exc:
            await accept_administrator_invitation(
                req,
                request=request,
                current_user=signed_in_user,
                session=AsyncMock(),
            )

    assert exc.value.status_code == 403
    assert "another college" in exc.value.detail.lower()


@pytest.mark.asyncio
async def test_invitation_lifecycle_end_to_end_isolated_db():
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    created_invite_ids = []
    created_emails = []
    test_client_ip = f"127.0.0.{uuid.uuid4().int % 200 + 20}"

    try:
        async with admin_engine.begin() as conn:
            super_admin_id = (
                await conn.execute(text("SELECT id FROM public.users WHERE role = 'SUPER_ADMIN' LIMIT 1"))
            ).scalar_one()

            tok_invalid_tld = secrets.token_urlsafe(32)
            inv_invalid_tld = uuid.uuid4()
            email_invalid_tld = f"invite-test-{uuid.uuid4().hex[:8]}@example.invalid"
            created_invite_ids.append(inv_invalid_tld)
            created_emails.append(email_invalid_tld)

            tok_valid = secrets.token_urlsafe(32)
            inv_valid = uuid.uuid4()
            email_valid = f"invite-test-{uuid.uuid4().hex[:8]}@example.com"
            created_invite_ids.append(inv_valid)
            created_emails.append(email_valid)

            tok_expired = secrets.token_urlsafe(32)
            inv_expired = uuid.uuid4()
            email_expired = f"invite-exp-{uuid.uuid4().hex[:8]}@example.com"
            created_invite_ids.append(inv_expired)

            tok_cross = secrets.token_urlsafe(32)
            inv_cross = uuid.uuid4()
            created_invite_ids.append(inv_cross)

            for iid, cid, email, tok, exp in [
                (inv_invalid_tld, uuid.UUID(AIT_COLLEGE_ID), email_invalid_tld, tok_invalid_tld, datetime.now(timezone.utc) + timedelta(days=1)),
                (inv_valid, uuid.UUID(AIT_COLLEGE_ID), email_valid, tok_valid, datetime.now(timezone.utc) + timedelta(days=1)),
                (inv_expired, uuid.UUID(AIT_COLLEGE_ID), email_expired, tok_expired, datetime.now(timezone.utc) - timedelta(hours=1)),
                (inv_cross, uuid.UUID(RCTI_COLLEGE_ID), email_valid, tok_cross, datetime.now(timezone.utc) + timedelta(days=1)),
            ]:
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.college_admin_invitations
                        (id, college_id, invited_by_user_id, email, full_name, role_in_college,
                         invitation_token_hash, status, expires_at, created_at, updated_at)
                        VALUES (:id, :cid, :by_id, :email, 'Disposable Admin', 'ADMIN', :hash, 'PENDING', :exp, now(), now())
                        """
                    ),
                    {
                        "id": iid,
                        "cid": cid,
                        "by_id": super_admin_id,
                        "email": email,
                        "hash": hashlib.sha256(tok.encode("utf-8")).hexdigest(),
                        "exp": exp,
                    },
                )

        transport = httpx.ASGITransport(
            app=app,
            raise_app_exceptions=False,
            client=(test_client_ip, 54321),
        )
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c1:
            r_invalid_tld = await c1.post(
                "/api/v1/auth/accept-invitation",
                json={
                    "invitation_token": tok_invalid_tld,
                    "full_name": "Disposable Admin",
                    "password": "StrongTestPassword!123",
                },
            )
            assert r_invalid_tld.status_code == 200, r_invalid_tld.text

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c2:
            r_info = await c2.get(f"/api/v1/auth/invitations/{tok_valid}")
            assert r_info.status_code == 200, r_info.text

            r_accept = await c2.post(
                "/api/v1/auth/accept-invitation",
                json={
                    "invitation_token": tok_valid,
                    "full_name": "Disposable Admin",
                    "password": "StrongTestPassword!123",
                },
            )
            assert r_accept.status_code == 200, r_accept.text
            payload = r_accept.json()["data"]
            assert payload["role"] == "COLLEGE_ADMIN"
            assert payload["college_id"] == AIT_COLLEGE_ID

            csrf = c2.cookies.get("csrf_token", "")
            r_cross = await c2.post(
                "/api/v1/auth/accept-invitation",
                json={
                    "invitation_token": tok_cross,
                    "full_name": "Disposable Admin",
                },
                headers={"Origin": "http://127.0.0.1:3001", "X-CSRF-Token": csrf},
            )
            assert r_cross.status_code == 403, r_cross.text

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c_login:
            r_login = await c_login.post(
                "/api/v1/auth/login",
                json={"email": email_valid, "password": "StrongTestPassword!123"},
                headers={"Origin": settings.BACKEND_CORS_ORIGINS[0]},
            )
            assert r_login.status_code == 200, r_login.text
            r_me = await c_login.get("/api/v1/auth/me")
            assert r_me.status_code == 200
            assert r_me.json()["data"]["email"] == email_valid

        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as c_err:
            for bad_tok in (tok_valid, tok_expired, "nonexistent-invitation-token"):
                r_err = await c_err.post(
                    "/api/v1/auth/accept-invitation",
                    json={
                        "invitation_token": bad_tok,
                        "full_name": "Disposable Admin",
                        "password": "StrongTestPassword!123",
                    },
                )
                assert r_err.status_code == 400, r_err.text
                assert "invalid, expired, or already used" in r_err.json()["detail"].lower()
    finally:
        await close_rate_limit_redis(app)
        redis_client = Redis.from_url(settings.CELERY_BROKER_URL, decode_responses=True)
        try:
            for ip in (test_client_ip,):
                for route in ("/api/v1/auth/accept-invitation", "/api/v1/auth/login"):
                    digest = hashlib.sha256(f"{ip}:{route}".encode("utf-8")).hexdigest()
                    await redis_client.delete(
                        f"rate-limit:{{{digest}}}:window",
                        f"rate-limit:{{{digest}}}:block",
                        f"rate-limit:{{{digest}}}:violations",
                    )
        finally:
            await redis_client.aclose()
        async with admin_engine.begin() as conn:
            for em in created_emails:
                u_rows = (
                    await conn.execute(text("SELECT id FROM public.users WHERE email = :email"), {"email": em})
                ).scalars().all()
                for uid in u_rows:
                    await conn.execute(text("DELETE FROM public.college_memberships WHERE user_id = :uid"), {"uid": uid})
                    await conn.execute(text("DELETE FROM public.users WHERE id = :uid"), {"uid": uid})
            for iid in created_invite_ids:
                await conn.execute(text("DELETE FROM public.college_admin_invitations WHERE id = :id"), {"id": iid})
        await admin_engine.dispose()
