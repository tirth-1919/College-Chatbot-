import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.analytics import (
    get_frequently_asked_questions,
    get_unanswered_questions,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "endpoint",
    [get_frequently_asked_questions, get_unanswered_questions],
)
async def test_college_admin_without_membership_cannot_query_arbitrary_tenant(endpoint):
    user = SimpleNamespace(id=uuid.uuid4(), role="COLLEGE_ADMIN")
    requested_college = uuid.uuid4()
    session = AsyncMock()

    with patch(
        "app.api.v1.analytics.MembershipRepository"
    ) as repository_type, patch(
        "app.api.v1.analytics.analytics_service"
    ) as analytics:
        repository_type.return_value.get_by_user_id = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as exc:
            await endpoint(
                college_id=requested_college,
                limit=10,
                current_user=user,
                session=session,
            )

    assert exc.value.status_code == 403
    analytics.get_frequently_asked_questions.assert_not_called()
    analytics.get_unanswered_questions.assert_not_called()

