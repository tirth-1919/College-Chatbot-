"""Verify chat-session INSERT RLS with the isolated application database role."""

import hashlib
import logging
import secrets
import uuid

import httpx
import pytest
from sqlalchemy import delete, event, text
from sqlalchemy.exc import DBAPIError

from app.database.connection import async_engine
from app.core.config import settings
from app.main import app
from app.models.chat import ChatSession
from app.models.user import User
from app.repositories.chat_repository import ChatRepository
from app.repositories.membership_repository import MembershipRepository
from app.repositories.user_repository import UserRepository
from app.security.jwt import create_access_token
from app.security.password import hash_password
from app.database.session import (
    AsyncSessionFactory,
    set_chat_visitor_token,
    set_rls_context,
)
from tests.config import (
    AIT_COLLEGE_ID,
    COLLEGE_ADMIN_EMAIL,
    RCTI_COLLEGE_ID,
    STUDENT_EMAIL,
    SUPER_ADMIN_EMAIL,
    verify_safety_guard,
)


AIT_ID = uuid.UUID(AIT_COLLEGE_ID)
RCTI_ID = uuid.UUID(RCTI_COLLEGE_ID)


@pytest.mark.asyncio
async def test_anonymous_http_creation_keeps_context_on_flush_connection(
    caplog,
    quiet_sql_logging,
):
    assert verify_safety_guard().get("status") == "SAFE"
    assert async_engine.sync_engine.hide_parameters
    caplog.set_level(logging.INFO, logger="college_chatbot.repositories.chat")
    connection_locations = {}

    def record_statement_connection(
        connection, cursor, statement, parameters, context, executemany
    ):
        location = (
            id(connection.connection.driver_connection),
            id(connection.get_transaction()),
        )
        normalized_statement = statement.lower()
        if "chat_session_rls_context_checkpoint" in normalized_statement:
            connection_locations["checkpoint"] = location
        elif (
            normalized_statement.lstrip().startswith("insert")
            and "chat_sessions" in normalized_statement
        ):
            connection_locations["insert"] = location

    event.listen(
        async_engine.sync_engine,
        "before_cursor_execute",
        record_statement_connection,
    )
    created_session_id = None
    visitor_token = None
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8000",
        ) as client:
            response = await client.post(
                "/api/v1/chat/sessions",
                headers={"X-College-ID": str(AIT_ID)},
                json={
                    "college_id": str(AIT_ID),
                    "session_title": "RLS transaction integration test",
                    "language": "en",
                },
            )

        assert response.status_code == 201
        response_data = response.json()["data"]
        created_session_id = uuid.UUID(response_data["id"])
        visitor_token = response_data["visitor_token"]
        assert connection_locations["checkpoint"] == connection_locations["insert"]
        assert (
            "tenant_context=VALID "
            f"resolved_tenant_id={AIT_ID} "
            "visitor_context=PRESENT visitor_hash=MATCH"
        ) in caplog.text
        assert visitor_token not in caplog.text
        assert hashlib.sha256(visitor_token.encode("utf-8")).hexdigest() not in caplog.text
    finally:
        event.remove(
            async_engine.sync_engine,
            "before_cursor_execute",
            record_statement_connection,
        )
        if created_session_id is not None and visitor_token is not None:
            async with AsyncSessionFactory() as cleanup_session:
                await set_rls_context(
                    cleanup_session,
                    college_id=AIT_ID,
                    user_id=None,
                    is_super_admin=False,
                )
                await set_chat_visitor_token(cleanup_session, visitor_token)
                await cleanup_session.execute(
                    delete(ChatSession).where(ChatSession.id == created_session_id)
                )
                await cleanup_session.commit()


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
    async with AsyncSessionFactory() as session:
        account = await UserRepository(session).get_auth_account_by_email(
            COLLEGE_ADMIN_EMAIL
        )
        if (
            not account
            or account.role != "COLLEGE_ADMIN"
            or not account.is_active
        ):
            return None

        await set_rls_context(
            session,
            college_id=AIT_ID,
            user_id=account.id,
            is_super_admin=False,
        )
        if not await MembershipRepository(session).user_belongs_to_college(
            account.id, AIT_ID
        ):
            return None
        return account.id


@pytest.mark.asyncio
async def test_ait_student_creates_session_and_history_stays_user_and_tenant_scoped(
    caplog, quiet_sql_logging
):
    assert verify_safety_guard().get("status") == "SAFE"
    async with AsyncSessionFactory() as lookup_session:
        student = await UserRepository(lookup_session).get_auth_account_by_email(
            STUDENT_EMAIL
        )
        assert student is not None
        assert student.role == "STUDENT"
        assert student.is_active
        assert await MembershipRepository(
            lookup_session
        ).user_belongs_to_college(student.id, AIT_ID)

    token = create_access_token(
        subject=str(student.id),
        role=student.role,
        additional_claims={"email": student.email},
    )
    csrf_token = "isolated-csrf-" + uuid.uuid4().hex
    headers = {
        "X-College-ID": str(AIT_ID),
        "Origin": settings.BACKEND_CORS_ORIGINS[0],
        "X-CSRF-Token": csrf_token,
    }
    connection_locations = {}
    created_session_id = None

    def record_statement_connection(
        connection, cursor, statement, parameters, context, executemany
    ):
        location = (
            id(connection.connection.driver_connection),
            id(connection.get_transaction()),
        )
        normalized_statement = statement.lower()
        if "chat_session_rls_context_checkpoint" in normalized_statement:
            connection_locations["checkpoint"] = location
        elif (
            normalized_statement.lstrip().startswith("insert")
            and "chat_sessions" in normalized_statement
        ):
            connection_locations["insert"] = location

    event.listen(
        async_engine.sync_engine,
        "before_cursor_execute",
        record_statement_connection,
    )
    caplog.set_level(logging.INFO, logger="college_chatbot.repositories.chat")
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8000",
            cookies={"access_token": token, "csrf_token": csrf_token},
        ) as client:
            response = await client.post(
                "/api/v1/chat/sessions",
                headers=headers,
                json={
                    "college_id": str(AIT_ID),
                    "session_title": "Authenticated AIT RLS integration",
                    "language": "en",
                },
            )
            assert response.status_code == 201
            created = response.json()["data"]
            created_session_id = uuid.UUID(created["id"])
            assert created["user_id"] == str(student.id)
            assert created["college_id"] == str(AIT_ID)
            assert created.get("visitor_token") is None
            assert connection_locations["checkpoint"] == connection_locations["insert"]
            assert f"resolved_tenant_id={AIT_ID}" in caplog.text
            assert f"resolved_user_id={student.id}" in caplog.text
            assert "authenticated_role=STUDENT" in caplog.text
            assert "membership_status=UNVERIFIED" in caplog.text
            assert "db_connection_continuity=SAME" in caplog.text
            assert "db_transaction_continuity=SAME" in caplog.text
            assert "db_backend_pid=" in caplog.text
            assert token not in caplog.text
            assert csrf_token not in caplog.text

            student_history = await client.get(
                "/api/v1/chat/sessions",
                headers=headers,
            )
            assert student_history.status_code == 200
            assert created["id"] in {
                item["id"] for item in student_history.json()["data"]
            }

            admin_id = await _find_ait_admin_id()
            assert admin_id is not None
            admin_token = create_access_token(
                subject=str(admin_id),
                role="COLLEGE_ADMIN",
                additional_claims={"email": COLLEGE_ADMIN_EMAIL},
            )
            admin_history = await client.get(
                "/api/v1/chat/sessions",
                headers={
                    "Authorization": f"Bearer {admin_token}",
                    "X-College-ID": str(AIT_ID),
                },
            )
            assert admin_history.status_code == 200
            assert created["id"] not in {
                item["id"] for item in admin_history.json()["data"]
            }

            other_tenant_history = await client.get(
                "/api/v1/chat/sessions",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-College-ID": str(RCTI_ID),
                },
            )
            assert other_tenant_history.status_code == 200
            assert other_tenant_history.json()["data"] == []
    finally:
        event.remove(
            async_engine.sync_engine,
            "before_cursor_execute",
            record_statement_connection,
        )
        if created_session_id is not None:
            async with AsyncSessionFactory() as cleanup_session:
                await set_rls_context(
                    cleanup_session,
                    college_id=AIT_ID,
                    user_id=student.id,
                    is_super_admin=False,
                )
                await cleanup_session.execute(
                    delete(ChatSession).where(ChatSession.id == created_session_id)
                )
                await cleanup_session.commit()


@pytest.mark.asyncio
async def test_unassigned_student_can_chat_in_multiple_public_colleges(
    quiet_sql_logging,
):
    assert verify_safety_guard().get("status") == "SAFE"
    user_id = uuid.uuid4()
    email = f"rls-unassigned-{uuid.uuid4().hex}@example.test"
    test_user = User(
        id=user_id,
        email=email,
        hashed_password=hash_password(secrets.token_urlsafe(24)),
        full_name="Isolated Unassigned RLS Student",
        role="STUDENT",
        is_verified=False,
        is_active=True,
    )
    async with AsyncSessionFactory() as setup_session:
        await set_rls_context(
            setup_session,
            college_id=None,
            user_id=user_id,
            is_super_admin=False,
        )
        await UserRepository(setup_session).create(test_user)
        await setup_session.commit()

    token = create_access_token(
        subject=str(user_id),
        role="STUDENT",
        additional_claims={"email": email},
    )
    csrf_token = "isolated-csrf-" + uuid.uuid4().hex
    created_session_ids = []
    try:
        async with AsyncSessionFactory() as check_session:
            assert not await MembershipRepository(
                check_session
            ).user_belongs_to_college(user_id, AIT_ID)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://127.0.0.1:8000",
            cookies={"access_token": token, "csrf_token": csrf_token},
        ) as client:
            for college_id in (AIT_ID, RCTI_ID):
                headers = {
                    "Authorization": f"Bearer {token}",
                    "X-College-ID": str(college_id),
                    "Origin": settings.BACKEND_CORS_ORIGINS[0],
                    "X-CSRF-Token": csrf_token,
                }
                response = await client.post(
                    "/api/v1/chat/sessions",
                    headers=headers,
                    json={
                        "college_id": str(college_id),
                        "session_title": f"Public chat in {college_id}",
                        "language": "en",
                    },
                )
                assert response.status_code == 201
                created_chat = response.json()["data"]
                created_session_ids.append(uuid.UUID(created_chat["id"]))
                assert created_chat["user_id"] == str(user_id)
                assert created_chat["college_id"] == str(college_id)

                history = await client.get(
                    "/api/v1/chat/sessions",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "X-College-ID": str(college_id),
                    },
                )
                assert history.status_code == 200
                assert created_chat["id"] in {
                    item["id"] for item in history.json()["data"]
                }
    finally:
        async with AsyncSessionFactory() as cleanup_session:
            super_admin = await UserRepository(
                cleanup_session
            ).get_auth_account_by_email(SUPER_ADMIN_EMAIL)
            assert (
                super_admin is not None
                and super_admin.role == "SUPER_ADMIN"
                and super_admin.is_active
            )
            await set_rls_context(
                cleanup_session,
                college_id=None,
                user_id=super_admin.id,
                is_super_admin=True,
            )
            if created_session_ids:
                await cleanup_session.execute(
                    delete(ChatSession).where(
                        ChatSession.id.in_(created_session_ids)
                    )
                )
            await cleanup_session.execute(delete(User).where(User.id == user_id))
            await cleanup_session.commit()


@pytest.mark.asyncio
async def test_super_admin_cookie_uses_active_database_identity_for_global_college_list(
    quiet_sql_logging,
):
    async with AsyncSessionFactory() as session:
        account = await UserRepository(session).get_auth_account_by_email(
            SUPER_ADMIN_EMAIL
        )
    assert account is not None
    assert account.role == "SUPER_ADMIN"
    assert account.is_active

    token = create_access_token(
        subject=str(account.id),
        role=account.role,
        additional_claims={"email": account.email},
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1:8000",
        cookies={"access_token": token},
    ) as client:
        response = await client.get("/api/v1/colleges?all_colleges=true")

    assert response.status_code == 200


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
async def test_rejected_insert_logs_only_safe_context_checkpoint(quiet_sql_logging, caplog):
    visitor_token = "isolated-visitor-token-" + uuid.uuid4().hex
    visitor_hash = hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
    caplog.set_level(logging.INFO, logger="college_chatbot.repositories.chat")

    async with AsyncSessionFactory() as session:
        try:
            await session.execute(
                text(
                    "SELECT set_config("
                    "'app.chat_visitor_token', :visitor_token, true)"
                ),
                {"visitor_token": visitor_token},
            )
            chat_session = ChatSession(
                id=uuid.uuid4(),
                college_id=AIT_ID,
                user_id=None,
                visitor_token_hash=visitor_hash,
                session_title="RLS checkpoint test",
                language="en",
                is_active=True,
            )

            with pytest.raises(DBAPIError, match="row-level security"):
                await ChatRepository(session).create_session(chat_session)
        finally:
            await session.rollback()

    assert (
        "tenant_context=INVALID resolved_tenant_id=null "
        "visitor_context=PRESENT visitor_hash=MATCH"
    ) in caplog.text
    assert visitor_token not in caplog.text
    assert visitor_hash not in caplog.text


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
