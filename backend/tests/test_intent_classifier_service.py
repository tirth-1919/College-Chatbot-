import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.analytics import get_college_intent_analytics
from app.services.analytics_service import AnalyticsService
from app.services.intent_classifier_service import IntentClassifierService


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How do I apply for admission?", "ADMISSION"),
        ("BCA ni fees ketli che?", "FEES"),
        ("Where is the library on campus?", "FACILITIES"),
        ("What is the computer engineering syllabus?", "ACADEMICS"),
        ("Do you offer MYSY scholarships?", "SCHOLARSHIPS"),
        ("What placement support is available?", "PLACEMENTS"),
        ("What is the admission last date?", "DEADLINES"),
        ("Is hostel accommodation available?", "HOSTEL"),
        ("પરીક્ષાનું ટાઈમટેબલ ક્યાં મળશે?", "EXAM"),
        ("प्रवेश की अंतिम तिथि क्या है?", "DEADLINES"),
        ("Tell me a joke", "OTHER"),
    ],
)
def test_classifies_supported_multilingual_intents(question, expected):
    assert IntentClassifierService.classify(question) == expected


@pytest.mark.asyncio
async def test_college_intent_analytics_returns_counts_only_and_scopes_query():
    college_id = uuid.uuid4()
    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = [
        "What is the admission last date?",
        "When is the admission deadline?",
        "BCA tuition fee?",
        "Tell me a joke",
    ]
    session.execute.return_value = result

    response = await AnalyticsService().get_college_intent_analytics(
        college_id=college_id,
        time_range="30D",
        session=session,
    )

    statement = str(session.execute.call_args.args[0])
    assert "chat_sessions.college_id" in statement
    assert response.college_id == college_id
    assert response.total_questions == 4
    counts = {item.intent: item.question_count for item in response.categories}
    assert counts["DEADLINES"] == 2
    assert counts["FEES"] == 1
    assert counts["OTHER"] == 1
    assert sum(item.percentage for item in response.categories) == 100.0
    assert not hasattr(response, "questions")


@pytest.mark.asyncio
async def test_college_admin_intent_analytics_uses_assigned_tenant_only():
    user = SimpleNamespace(id=uuid.uuid4(), role="COLLEGE_ADMIN")
    assigned_college_id = uuid.uuid4()
    requested_other_college_id = uuid.uuid4()
    session = AsyncMock()
    expected = SimpleNamespace(total_questions=0)

    with (
        patch("app.api.v1.analytics.MembershipRepository") as repository_type,
        patch("app.api.v1.analytics.analytics_service") as analytics,
    ):
        repository_type.return_value.get_by_user_id = AsyncMock(
            return_value=SimpleNamespace(college_id=assigned_college_id)
        )
        analytics.get_college_intent_analytics = AsyncMock(return_value=expected)

        response = await get_college_intent_analytics(
            college_id=requested_other_college_id,
            time_range="30D",
            current_user=user,
            session=session,
        )

    analytics.get_college_intent_analytics.assert_awaited_once_with(
        college_id=assigned_college_id,
        time_range="30D",
        session=session,
    )
    assert response.data is expected


@pytest.mark.asyncio
async def test_college_admin_without_membership_cannot_read_intent_analytics():
    user = SimpleNamespace(id=uuid.uuid4(), role="COLLEGE_ADMIN")
    session = AsyncMock()

    with (
        patch("app.api.v1.analytics.MembershipRepository") as repository_type,
        patch("app.api.v1.analytics.analytics_service") as analytics,
    ):
        repository_type.return_value.get_by_user_id = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc:
            await get_college_intent_analytics(
                college_id=uuid.uuid4(),
                time_range="30D",
                current_user=user,
                session=session,
            )

    assert exc.value.status_code == 403
    analytics.get_college_intent_analytics.assert_not_called()
