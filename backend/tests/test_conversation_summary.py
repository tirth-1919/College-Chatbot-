import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.tasks import conversation_summary_tasks as summary_tasks


def _messages(count: int):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    messages = []
    for index in range(count):
        messages.extend(
            [
                SimpleNamespace(
                    id=uuid.uuid4(),
                    created_at=start + timedelta(seconds=index * 2),
                    sender_role="user",
                    message_text=f"Question {index + 1}",
                ),
                SimpleNamespace(
                    id=uuid.uuid4(),
                    created_at=start + timedelta(seconds=index * 2 + 1),
                    sender_role="assistant",
                    message_text=f"Answer {index + 1}",
                ),
            ]
        )
    return messages


def test_summary_prompt_includes_only_turns_after_previous_summary():
    prompt = summary_tasks._build_summary_prompt(
        _messages(20),
        previous_summary="Topics from the first ten replies.",
        previous_count=10,
        target_count=20,
    )

    assert "Existing summary:\nTopics from the first ten replies." in prompt
    assert "Question 10" not in prompt
    assert "Answer 10" not in prompt
    assert "Question 11" in prompt
    assert "Answer 20" in prompt


@pytest.mark.asyncio
async def test_summary_generation_is_tenant_scoped_and_persists_provider_result():
    college_id = uuid.uuid4()
    session_id = uuid.uuid4()
    chat_session = SimpleNamespace(
        college_id=college_id,
        language="hi",
        messages=_messages(20),
        summary_message_count=10,
        conversation_summary="Earlier topics.",
    )
    repository = SimpleNamespace(
        get_session=AsyncMock(return_value=chat_session),
        count_assistant_messages=AsyncMock(return_value=20),
        save_conversation_summary=AsyncMock(return_value=True),
    )
    ai_result = {"text": "Updated summary.", "provider": "GEMINI"}

    class TenantContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, _exc_type, _exc_value, _traceback):
            return False

    with (
        patch.object(
            summary_tasks,
            "tenant_session",
            return_value=TenantContext(),
        ) as tenant_session,
        patch.object(summary_tasks, "ChatRepository", return_value=repository),
        patch.object(
            summary_tasks.ai_provider_service,
            "generate_response",
            new=AsyncMock(return_value=ai_result),
        ) as generate_response,
    ):
        result = await summary_tasks._generate_conversation_summary(
            college_id,
            session_id,
            20,
        )

    assert result is True
    tenant_session.assert_called_once_with(
        college_id=college_id,
        user_id=summary_tasks._SYSTEM_ACTOR_ID,
        is_super_admin=True,
    )
    generate_response.assert_awaited_once()
    assert generate_response.await_args.kwargs["language"] == "hi"
    repository.save_conversation_summary.assert_awaited_once_with(
        session_id,
        20,
        "Updated summary.",
    )
