import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1 import chat as chat_api
from app.models.user import User
from app.schemas.chat import RenameSessionRequest
from app.services.session_title_service import generate_session_title


def test_generated_session_title_uses_three_to_five_relevant_words():
    title = generate_session_title(
        "What are the admission deadlines for computer engineering?"
    )

    assert title == "Admission Deadlines Computer Engineering"
    assert 3 <= len(title.split()) <= 5


def test_generated_session_title_pads_short_questions_without_inventing_facts():
    assert generate_session_title("Fees") == "Fees College Information"
    assert generate_session_title("Fees details") == "Fees Details College"
    assert generate_session_title("???") == "College Chat Information"


def test_generated_session_title_preserves_non_latin_words():
    title = generate_session_title("કોલેજ પ્રવેશ ફી માહિતી")

    assert 3 <= len(title.split()) <= 5
    assert title.startswith("કોલેજ")


def _session_for_title(title="New Conversation", customized=False):
    session_id = uuid.uuid4()
    college_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    messages = [
        SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            sender_role="user",
            message_text="What are the admission deadlines for computer engineering?",
            is_verified=False,
            answer_source_type="NO_RELIABLE_INFORMATION",
            token_count=8,
            created_at=created_at,
        ),
        SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            sender_role="assistant",
            message_text="Please contact the college for verified dates.",
            is_verified=False,
            answer_source_type="NO_RELIABLE_INFORMATION",
            token_count=8,
            created_at=created_at,
        ),
    ]
    return SimpleNamespace(
        id=session_id,
        college_id=college_id,
        user_id=uuid.uuid4(),
        session_title=title,
        session_title_customized=customized,
        language="en",
        is_active=True,
        created_at=created_at,
        updated_at=created_at,
        messages=messages,
    )


@pytest.mark.asyncio
async def test_auto_title_updates_only_an_untouched_completed_session():
    chat_session = _session_for_title()
    repo = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        update_session=AsyncMock(return_value=chat_session),
    )
    admin = User(
        id=uuid.uuid4(),
        email="admin@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Admin",
        role="SUPER_ADMIN",
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=chat_session.college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.auto_title_chat_session(
            chat_session.id, MagicMock(), admin, AsyncMock(), None
        )

    assert response.data is not None
    assert response.data.session_title == "Admission Deadlines Computer Engineering"
    repo.update_session.assert_awaited_once_with(chat_session)


@pytest.mark.asyncio
async def test_auto_title_does_not_replace_a_custom_session_title():
    chat_session = _session_for_title("My admission research", customized=True)
    repo = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        update_session=AsyncMock(return_value=chat_session),
    )
    admin = User(
        id=uuid.uuid4(),
        email="admin@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Admin",
        role="SUPER_ADMIN",
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=chat_session.college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.auto_title_chat_session(
            chat_session.id, MagicMock(), admin, AsyncMock(), None
        )

    assert response.data is not None
    assert response.data.session_title == "My admission research"
    repo.update_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_title_waits_until_an_assistant_answer_exists():
    chat_session = _session_for_title()
    chat_session.messages = chat_session.messages[:1]
    repo = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        update_session=AsyncMock(return_value=chat_session),
    )
    admin = User(
        id=uuid.uuid4(),
        email="admin@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Admin",
        role="SUPER_ADMIN",
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=chat_session.college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.auto_title_chat_session(
            chat_session.id, MagicMock(), admin, AsyncMock(), None
        )

    assert response.data is not None
    assert response.data.session_title == "New Conversation"
    repo.update_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_manual_rename_marks_the_title_as_customized():
    chat_session = _session_for_title()
    repo = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        update_session=AsyncMock(return_value=chat_session),
    )
    admin = User(
        id=uuid.uuid4(),
        email="admin@example.test",
        hashed_password="not-a-real-password",
        full_name="Test Admin",
        role="SUPER_ADMIN",
    )

    with (
        patch.object(chat_api, "_requested_college_id", return_value=chat_session.college_id),
        patch.object(chat_api, "_set_chat_context", new_callable=AsyncMock),
        patch.object(chat_api, "ChatRepository", return_value=repo),
    ):
        response = await chat_api.rename_chat_session(
            chat_session.id,
            RenameSessionRequest(session_title="My custom title"),
            MagicMock(),
            admin,
            AsyncMock(),
            None,
        )

    assert response.data is not None
    assert chat_session.session_title == "My custom title"
    assert chat_session.session_title_customized is True
    repo.update_session.assert_awaited_once_with(chat_session)
