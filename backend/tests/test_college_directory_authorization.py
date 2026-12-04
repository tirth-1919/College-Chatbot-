import logging
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.api.v1.colleges import get_optional_current_user
from app.database.session import get_db
from app.main import app
from app.repositories.college_repository import CollegeRepository
from app.repositories.membership_repository import MembershipRepository


AIT_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
RCTI_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")


@pytest.mark.parametrize(
    ("role", "membership_ids", "query", "expected_status", "expected_kwargs"),
    [
        (None, [], "", 200, {"only_approved": True, "college_ids": None}),
        ("STUDENT", [], "", 200, {"only_approved": True, "college_ids": None}),
        (
            "STUDENT",
            [AIT_ID],
            "",
            200,
            {"only_approved": True, "college_ids": [AIT_ID]},
        ),
        (
            "COLLEGE_ADMIN",
            [AIT_ID, RCTI_ID],
            "",
            200,
            {"only_approved": True, "college_ids": [AIT_ID]},
        ),
        (
            "COLLEGE_ADMIN",
            [RCTI_ID],
            "",
            200,
            {"only_approved": True, "college_ids": [RCTI_ID]},
        ),
        ("SUPER_ADMIN", [], "", 200, {"only_approved": True, "college_ids": None}),
        ("SUPER_ADMIN", [], "?all_colleges=true", 200, {"only_approved": False, "college_ids": None}),
        ("COLLEGE_ADMIN", [AIT_ID], "?all_colleges=true", 403, None),
        ("STUDENT", [], "?all_colleges=true", 403, None),
    ],
)
def test_college_directory_is_limited_by_role_and_membership(
    role, membership_ids, query, expected_status, expected_kwargs, caplog
):
    user = SimpleNamespace(id=uuid.uuid4(), role=role) if role else None

    async def override_user():
        return user

    async def override_db():
        yield object()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_optional_current_user] = override_user
    app.dependency_overrides[get_db] = override_db
    try:
        with (
            patch.object(
                CollegeRepository, "list_colleges", new_callable=AsyncMock
            ) as list_colleges,
            patch.object(
                MembershipRepository, "list_by_user_id", new_callable=AsyncMock
            ) as list_memberships,
            patch.object(
                MembershipRepository, "get_by_user_id", new_callable=AsyncMock
            ) as get_membership,
            caplog.at_level(logging.WARNING, logger="httpx2"),
            TestClient(app) as client,
        ):
            list_colleges.return_value = []
            list_memberships.return_value = [
                SimpleNamespace(college_id=college_id)
                for college_id in membership_ids
            ]
            get_membership.return_value = (
                SimpleNamespace(college_id=membership_ids[0])
                if membership_ids
                else None
            )
            response = client.get(f"/api/v1/colleges{query}")

        assert response.status_code == expected_status
        if expected_kwargs is None:
            list_colleges.assert_not_awaited()
        else:
            list_colleges.assert_awaited_once_with(**expected_kwargs)
        if role == "STUDENT" and not query:
            list_memberships.assert_awaited_once_with(user.id)
        else:
            list_memberships.assert_not_awaited()
        if role == "COLLEGE_ADMIN" and not query:
            get_membership.assert_awaited_once_with(user.id)
        else:
            get_membership.assert_not_awaited()
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
