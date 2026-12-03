from datetime import datetime, timezone
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.api.v1 import college_admin as college_admin_api
from app.api.v1.feedback import submit_feedback
from app.models.audit import AuditLog
from app.repositories.college_admin_repository import CollegeAdminRepository
from app.schemas.college_admin import CollegeFeedbackReviewRequest
from app.schemas.support_and_analytics import FeedbackCreateRequest


def _feedback_record(
    *,
    college_id: uuid.UUID,
    status: str = "OPEN",
) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    message = SimpleNamespace(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        message_text="The assistant answer",
        created_at=now,
    )
    return SimpleNamespace(
        id=uuid.uuid4(),
        college_id=college_id,
        message_id=message.id,
        session_id=message.session_id,
        user=SimpleNamespace(email="student@example.edu"),
        message=message,
        rating=-1,
        category="INCORRECT_INFO",
        comments="The date is wrong.",
        review_status=status,
        reviewed_at=None,
        review_notes=None,
        created_at=now,
    )


@pytest.mark.asyncio
async def test_review_queue_returns_context_and_uses_current_college(monkeypatch):
    college_id = uuid.uuid4()
    feedback = _feedback_record(college_id=college_id)
    fake_repo = SimpleNamespace(
        list_negative_feedback=AsyncMock(return_value=[(feedback, "When is the deadline?")])
    )
    monkeypatch.setattr(
        college_admin_api,
        "CollegeAdminRepository",
        lambda session: fake_repo,
    )
    ctx = SimpleNamespace(
        college=SimpleNamespace(id=college_id),
        session=object(),
    )

    response = await college_admin_api.list_feedback_review_queue(
        review_status="OPEN",
        limit=50,
        offset=0,
        ctx=ctx,
    )

    fake_repo.list_negative_feedback.assert_awaited_once_with(
        college_id,
        review_status="OPEN",
        limit=50,
        offset=0,
    )
    item = response.data[0]
    assert item.question == "When is the deadline?"
    assert item.answer == "The assistant answer"
    assert item.review_status == "OPEN"
    assert item.rating == -1


@pytest.mark.asyncio
async def test_review_action_records_actor_and_returns_not_found_for_other_tenant(monkeypatch):
    college_id = uuid.uuid4()
    feedback = _feedback_record(college_id=college_id, status="IN_PROGRESS")
    actor_id = uuid.uuid4()
    fake_repo = SimpleNamespace(
        update_negative_feedback_review=AsyncMock(return_value=feedback)
    )
    monkeypatch.setattr(
        college_admin_api,
        "CollegeAdminRepository",
        lambda session: fake_repo,
    )
    ctx = SimpleNamespace(
        college=SimpleNamespace(id=college_id),
        user=SimpleNamespace(id=actor_id),
        session=object(),
    )

    response = await college_admin_api.update_feedback_review(
        feedback.id,
        CollegeFeedbackReviewRequest(status="IN_PROGRESS", review_notes="Investigating."),
        ctx,
    )

    fake_repo.update_negative_feedback_review.assert_awaited_once_with(
        college_id,
        feedback.id,
        actor_id,
        "IN_PROGRESS",
        "Investigating.",
    )
    assert response.data["review_status"] == "IN_PROGRESS"

    fake_repo.update_negative_feedback_review.return_value = None
    with pytest.raises(HTTPException) as exc_info:
        await college_admin_api.update_feedback_review(
            uuid.uuid4(),
            CollegeFeedbackReviewRequest(status="RESOLVED"),
            ctx,
        )
    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_review_queue_query_requires_matching_tenant_and_answer_message():
    class EmptyResult:
        def scalars(self):
            return self

        def all(self):
            return []

    session = SimpleNamespace(execute=AsyncMock(return_value=EmptyResult()))
    college_id = uuid.uuid4()

    await CollegeAdminRepository(session).list_negative_feedback(college_id)

    statement = str(session.execute.await_args.args[0]).lower()
    assert "feedback.college_id =" in statement
    assert "chat_sessions.college_id =" in statement
    assert "feedback.rating <" in statement
    assert "lower(chat_messages.sender_role)" in statement


@pytest.mark.asyncio
async def test_review_update_records_actor_timestamp_and_audit_transition():
    college_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    feedback = _feedback_record(college_id=college_id)

    class QueryResult:
        def scalar_one_or_none(self):
            return feedback

    session = SimpleNamespace(
        execute=AsyncMock(return_value=QueryResult()),
        add=Mock(),
        flush=AsyncMock(),
    )

    updated = await CollegeAdminRepository(session).update_negative_feedback_review(
        college_id,
        feedback.id,
        actor_id,
        "RESOLVED",
        "Verified the correct deadline.",
    )

    assert updated is feedback
    assert feedback.review_status == "RESOLVED"
    assert feedback.reviewed_by_user_id == actor_id
    assert feedback.reviewed_at is not None
    assert feedback.review_notes == "Verified the correct deadline."
    audit_entry = session.add.call_args.args[0]
    assert isinstance(audit_entry, AuditLog)
    assert audit_entry.college_id == college_id
    assert audit_entry.actor_user_id == actor_id
    assert audit_entry.payload_diff == {
        "previous_status": "OPEN",
        "new_status": "RESOLVED",
    }


@pytest.mark.asyncio
async def test_feedback_submission_rejects_mismatched_college():
    message = SimpleNamespace(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        sender_role="assistant",
    )
    chat_session = SimpleNamespace(college_id=uuid.uuid4())

    class QueryResult:
        def __init__(self, value):
            self.value = value

        def scalar_one_or_none(self):
            return self.value

    session = SimpleNamespace(
        execute=AsyncMock(side_effect=[QueryResult(message), QueryResult(chat_session)]),
        add=Mock(),
        commit=AsyncMock(),
    )
    request = FeedbackCreateRequest(
        message_id=message.id,
        rating=-1,
        college_id=uuid.uuid4(),
    )

    with pytest.raises(HTTPException) as exc_info:
        await submit_feedback(request, None, session)

    assert exc_info.value.status_code == 403
    session.add.assert_not_called()
    session.commit.assert_not_awaited()
