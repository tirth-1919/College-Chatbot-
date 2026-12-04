import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import chat as chat_api
from app.repositories.chat_repository import ChatRepository
from app.models.user import User


def _user(role="STUDENT"):
    return User(
        id=uuid.uuid4(),
        email="student@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Student",
        role=role,
    )


def _session(user_id, archived_at):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=uuid.uuid4(),
        college_id=uuid.uuid4(),
        user_id=user_id,
        session_title="Admissions Research",
        session_title_customized=False,
        archived_at=archived_at,
        language="en",
        is_active=True,
        created_at=now,
        updated_at=now,
        messages=[],
    )


@pytest.mark.asyncio
async def test_list_sessions_selects_archived_view():
    user = _user()
    college_id = uuid.uuid4()
    repo = SimpleNamespace(
        list_user_sessions=AsyncMock(return_value=[]),
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.list_chat_sessions(
            MagicMock(), college_id, True, user, AsyncMock()
        )

    repo.list_user_sessions.assert_awaited_once_with(
        user.id, college_id=college_id, archived_only=True
    )
    assert response.data == []


@pytest.mark.asyncio
async def test_list_sessions_returns_user_owned_sessions_in_repository_order():
    user = _user()
    college_id = uuid.uuid4()
    sessions = [_session(user.id, None), _session(user.id, None)]
    for chat_session in sessions:
        chat_session.college_id = college_id
    repo = SimpleNamespace(list_user_sessions=AsyncMock(return_value=sessions))

    with (
        patch.object(chat_api, "_requested_college_id", return_value=college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.list_chat_sessions(
            MagicMock(), college_id, False, user, AsyncMock()
        )

    repo.list_user_sessions.assert_awaited_once_with(
        user.id, college_id=college_id, archived_only=False
    )
    assert [item.id for item in response.data] == [item.id for item in sessions]


@pytest.mark.asyncio
async def test_list_sessions_returns_empty_history_for_authenticated_user():
    user = _user()
    college_id = uuid.uuid4()
    repo = SimpleNamespace(list_user_sessions=AsyncMock(return_value=[]))

    with (
        patch.object(chat_api, "_requested_college_id", return_value=college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.list_chat_sessions(
            MagicMock(), college_id, False, user, AsyncMock()
        )

    assert response.success is True
    assert response.data == []


@pytest.mark.asyncio
async def test_list_user_sessions_query_filters_owner_tenant_and_orders_recent_first():
    database = AsyncMock(spec=AsyncSession)
    database.execute.return_value = SimpleNamespace(
        scalars=MagicMock(return_value=SimpleNamespace(all=MagicMock(return_value=[])))
    )
    repository = ChatRepository(database)
    user_id = uuid.uuid4()
    college_id = uuid.uuid4()

    await repository.list_user_sessions(user_id, college_id=college_id)

    statement = str(
        database.execute.await_args.args[0].compile(dialect=postgresql.dialect())
    )
    assert "chat_sessions.user_id =" in statement
    assert "chat_sessions.college_id =" in statement
    assert "chat_sessions.archived_at IS NULL" in statement
    assert "ORDER BY chat_sessions.updated_at DESC" in statement


@pytest.mark.asyncio
async def test_restore_clears_archive_state_without_deleting_messages():
    user = _user()
    chat_session = _session(user.id, datetime.now(timezone.utc) - timedelta(days=100))
    repo = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        update_session=AsyncMock(return_value=chat_session),
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=chat_session.college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.restore_chat_session(
            chat_session.id, MagicMock(), user, AsyncMock(), None
        )

    assert response.data is not None
    assert response.data.archived_at is None
    assert chat_session.archived_at is None
    repo.update_session.assert_awaited_once_with(chat_session)


@pytest.mark.asyncio
async def test_archive_query_is_tenant_and_recent_message_scoped():
    database = AsyncMock(spec=AsyncSession)
    database.execute.return_value = SimpleNamespace(
        scalars=MagicMock(return_value=SimpleNamespace(all=MagicMock(return_value=[1, 2, 3, 4])))
    )
    repo = ChatRepository(database)
    college_id = uuid.uuid4()
    inactive_before = datetime.now(timezone.utc) - timedelta(days=90)

    archived_count = await repo.archive_inactive_sessions_for_college(
        college_id, inactive_before
    )

    statement = str(database.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "chat_sessions.college_id =" in statement
    assert "chat_sessions.archived_at IS NULL" in statement
    assert "chat_sessions.updated_at <" in statement
    assert "chat_messages.created_at >=" in statement
    assert "NOT (EXISTS" in statement
    assert archived_count == 4


@pytest.mark.asyncio
async def test_anonymous_archive_query_only_selects_expired_visitor_sessions():
    database = AsyncMock(spec=AsyncSession)
    database.execute.return_value = SimpleNamespace(
        scalars=MagicMock(return_value=SimpleNamespace(all=MagicMock(return_value=[uuid.uuid4()])))
    )
    repo = ChatRepository(database)
    college_id = uuid.uuid4()
    inactive_before = datetime.now(timezone.utc) - timedelta(hours=24)

    await repo.archive_expired_anonymous_sessions_for_college(
        college_id, inactive_before
    )

    statement = str(database.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "chat_sessions.college_id =" in statement
    assert "chat_sessions.user_id IS NULL" in statement
    assert "chat_sessions.archived_at IS NULL" in statement
    assert "chat_sessions.updated_at <" in statement
    assert "chat_messages.created_at >=" in statement
