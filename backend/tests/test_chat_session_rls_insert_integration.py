"""Verify chat-session INSERT RLS with the isolated application database role."""

import hashlib
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.connection import async_engine
from app.database.session import (
    AsyncSessionFactory,
    set_chat_visitor_token,
    set_rls_context,
)
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    COLLEGE_ADMIN_EMAIL,
    RCTI_COLLEGE_ID,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


AIT_ID = uuid.UUID(AIT_COLLEGE_ID)
RCTI_ID = uuid.UUID(RCTI_COLLEGE_ID)


@pytest.fixture
def quiet_sql_logging():
    previous_echo = async_engine.sync_engine.echo
    async_engine.sync_engine.echo = False
    try:
        yield
    finally:
        async_engine.sync_engine.echo = previous_echo


async def _attempt_insert(
    *,
    row_college_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    tenant_context_id: uuid.UUID | None = None,
    visitor_token: str | None = None,
    set_tenant_context: bool = True,
    set_visitor_token_context: bool = True,
):
    async with AsyncSessionFactory() as session:
        try:
            if set_tenant_context:
                await set_rls_context(
                    session,
                    college_id=tenant_context_id,
                    user_id=user_id,
                    is_super_admin=False,
                )
                if set_visitor_token_context:
                    await set_chat_visitor_token(session, visitor_token)
            elif visitor_token is not None:
                await session.execute(
                    text(
                        "SELECT set_config("
                        "'app.chat_visitor_token', :visitor_token, true)"
                    ),
                    {"visitor_token": visitor_token},
                )

            visitor_hash = (
                hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
                if visitor_token is not None
                else None
            )
            await session.execute(
                text(
                    """
                    INSERT INTO public.chat_sessions (
                        id,
                        college_id,
                        user_id,
                        visitor_token_hash,
                        session_title,
                        language,
                        is_active
                    )
                    VALUES (
                        :id,
                        :college_id,
                        :user_id,
                        :visitor_token_hash,
                        'RLS test session',
                        'en',
                        TRUE
                    )
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "college_id": row_college_id,
                    "user_id": user_id,
                    "visitor_token_hash": visitor_hash,
                },
            )
        finally:
            await session.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("college_id", [AIT_ID, RCTI_ID])
async def test_anonymous_visitor_can_create_session_with_matching_tenant_and_token(
    college_id, quiet_sql_logging
):
    visitor_token = "isolated-visitor-token-" + uuid.uuid4().hex

    await _attempt_insert(
        row_college_id=college_id,
        tenant_context_id=college_id,
        visitor_token=visitor_token,
    )


async def _find_ait_admin_id():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.connect() as connection:
            return await connection.scalar(
                text(
                    """
                    SELECT account.id
                    FROM public.users AS account
                    JOIN public.college_memberships AS membership
                      ON membership.user_id = account.id
                    WHERE account.email = :email
                      AND account.role::text = 'COLLEGE_ADMIN'
                      AND account.is_active
                      AND membership.college_id = :college_id
                      AND membership.role_in_college::text = 'ADMIN'
                    LIMIT 1
                    """
                ),
                {
                    "email": COLLEGE_ADMIN_EMAIL,
                    "college_id": AIT_ID,
                },
            )
    finally:
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_authenticated_user_can_create_session_in_signed_tenant(
    quiet_sql_logging,
):
    user_id = await _find_ait_admin_id()
    if user_id is None:
        pytest.skip("isolated test database has no active AIT college-admin fixture")

    await _attempt_insert(
        row_college_id=AIT_ID,
        user_id=user_id,
        tenant_context_id=AIT_ID,
    )


@pytest.mark.asyncio
async def test_anonymous_insert_is_rejected_when_visitor_token_context_is_missing(
    quiet_sql_logging,
):
    visitor_token = "isolated-visitor-token-" + uuid.uuid4().hex

    with pytest.raises(DBAPIError, match="row-level security"):
        await _attempt_insert(
            row_college_id=AIT_ID,
            tenant_context_id=AIT_ID,
            visitor_token=visitor_token,
            set_visitor_token_context=False,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "set_unverified_visitor_token",
    [False, True],
    ids=["missing-context", "unsigned-tenant-context"],
)
async def test_anonymous_insert_is_rejected_without_valid_signed_tenant_context(
    set_unverified_visitor_token, quiet_sql_logging
):
    visitor_token = "isolated-visitor-token-" + uuid.uuid4().hex

    async with AsyncSessionFactory() as session:
        try:
            if set_unverified_visitor_token:
                await session.execute(
                    text(
                        """
                        SELECT
                            set_config(
                                'app.current_college_id',
                                :college_id,
                                true
                            ),
                            set_config(
                                'app.chat_visitor_token',
                                :visitor_token,
                                true
                            )
                        """
                    ),
                    {
                        "college_id": str(AIT_ID),
                        "visitor_token": visitor_token,
                    },
                )
            await session.execute(
                text(
                    """
                    INSERT INTO public.chat_sessions (
                        id,
                        college_id,
                        user_id,
                        visitor_token_hash,
                        session_title,
                        language,
                        is_active
                    )
                    VALUES (
                        :id,
                        :college_id,
                        NULL,
                        :visitor_token_hash,
                        'RLS test session',
                        'en',
                        TRUE
                    )
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "college_id": AIT_ID,
                    "visitor_token_hash": hashlib.sha256(
                        visitor_token.encode("utf-8")
                    ).hexdigest(),
                },
            )
        except DBAPIError as exc:
            assert "row-level security" in str(exc).lower()
        else:
            pytest.fail("chat_sessions INSERT unexpectedly succeeded without valid context")
        finally:
            await session.rollback()


@pytest.mark.asyncio
async def test_visitor_insert_is_rejected_for_a_different_college(quiet_sql_logging):
    visitor_token = "isolated-visitor-token-" + uuid.uuid4().hex

    with pytest.raises(DBAPIError, match="row-level security"):
        await _attempt_insert(
            row_college_id=RCTI_ID,
            tenant_context_id=AIT_ID,
            visitor_token=visitor_token,
        )
