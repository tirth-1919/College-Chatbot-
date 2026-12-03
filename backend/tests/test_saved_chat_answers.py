import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.chat import list_saved_chat_answers, save_chat_answer


def _request(college_id: uuid.UUID):
    request = MagicMock()
    request.headers.get.return_value = str(college_id)
    return request


@pytest.mark.asyncio
async def test_saved_answer_routes_require_a_signed_in_user():
    with pytest.raises(HTTPException) as error:
        await list_saved_chat_answers(_request(uuid.uuid4()), None, AsyncMock())

    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_student_can_save_only_an_owned_assistant_answer():
    user_id, college_id, session_id, message_id = (uuid.uuid4() for _ in range(4))
    user = SimpleNamespace(id=user_id, role="STUDENT")
    message = SimpleNamespace(
        id=message_id,
        session_id=session_id,
        sender_role="assistant",
    )
    chat_session = SimpleNamespace(
        id=session_id,
        college_id=college_id,
        user_id=user_id,
    )
    repository = SimpleNamespace(
        get_message=AsyncMock(return_value=message),
        get_session_summary=AsyncMock(return_value=chat_session),
        save_answer=AsyncMock(),
    )

    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
    ):
        response = await save_chat_answer(
            message_id,
            _request(college_id),
            user,
            AsyncMock(),
        )

    assert response.data is True
    repository.save_answer.assert_awaited_once_with(user_id, college_id, message_id)


@pytest.mark.asyncio
async def test_student_cannot_save_a_user_message():
    college_id, message_id = uuid.uuid4(), uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4(), role="STUDENT")
    repository = SimpleNamespace(
        get_message=AsyncMock(
            return_value=SimpleNamespace(
                id=message_id,
                session_id=uuid.uuid4(),
                sender_role="user",
            )
        ),
        save_answer=AsyncMock(),
    )

    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
        pytest.raises(HTTPException) as error,
    ):
        await save_chat_answer(
            message_id,
            _request(college_id),
            user,
            AsyncMock(),
        )

    assert error.value.status_code == 400
    repository.save_answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_saved_answers_are_serialized_as_bookmarked_messages():
    college_id, message_id, user_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = SimpleNamespace(id=user_id, role="STUDENT")
    saved_answer = SimpleNamespace(created_at=datetime.now(timezone.utc))
    message = SimpleNamespace(
        id=message_id,
        session_id=uuid.uuid4(),
        sender_role="assistant",
        message_text="Admissions are described in the official notice.",
        is_verified=True,
        answer_source_type="OFFICIAL_WEBSITE",
        source_citations=[],
        token_count=7,
        model_used="Gemini",
        created_at=datetime.now(timezone.utc),
    )
    repository = SimpleNamespace(
        list_saved_answers=AsyncMock(return_value=[(saved_answer, message)])
    )

    with (
        patch("app.api.v1.chat._set_chat_context", new=AsyncMock()),
        patch("app.api.v1.chat.ChatRepository", return_value=repository),
    ):
        response = await list_saved_chat_answers(
            _request(college_id),
            user,
            AsyncMock(),
        )

    assert response.data[0].message.id == message_id
    assert response.data[0].message.is_saved is True
