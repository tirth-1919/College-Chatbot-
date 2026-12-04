"""Authorization coverage for global administration endpoints."""

import logging
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.colleges import get_optional_current_user
from app.dependencies.auth import get_current_user
from app.database.session import get_db
from app.main import app
from app.repositories.college_repository import CollegeRepository
from app.repositories.registration_repository import RegistrationRepository
from app.repositories.super_admin_repository import SuperAdminRepository
from app.repositories.user_repository import UserRepository


@pytest.mark.parametrize(
    ("role", "expected_status"),
    [
        ("SUPER_ADMIN", 200),
        ("COLLEGE_ADMIN", 403),
        ("STUDENT", 403),
    ],
)
def test_global_endpoints_require_super_admin(role, expected_status, monkeypatch, caplog):
    user = SimpleNamespace(id=uuid.uuid4(), role=role, is_active=True)

    async def override_current_user():
        return user

    async def override_optional_user():
        return user

    async def override_get_db():
        yield object()

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_current_user] = override_current_user
    app.dependency_overrides[get_optional_current_user] = override_optional_user
    app.dependency_overrides[get_db] = override_get_db

    monkeypatch.setattr(CollegeRepository, "list_colleges", AsyncMock(return_value=[]))
    monkeypatch.setattr(UserRepository, "list_users", AsyncMock(return_value=[]))
    monkeypatch.setattr(RegistrationRepository, "list_registrations", AsyncMock(return_value=[]))
    monkeypatch.setattr(SuperAdminRepository, "list_registrations", AsyncMock(return_value=[]))
    monkeypatch.setattr(SuperAdminRepository, "list_college_admins", AsyncMock(return_value=[]))

    endpoints = (
        "/api/v1/colleges?all_colleges=true",
        "/api/v1/super-admin/registrations?status_filter=ALL",
        "/api/v1/users?limit=50",
        "/api/v1/super-admin/admins",
    )
    try:
        with caplog.at_level(logging.WARNING, logger="httpx2"), TestClient(app) as client:
            responses = [client.get(endpoint) for endpoint in endpoints]
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)

    assert [response.status_code for response in responses] == [expected_status] * len(endpoints)


def test_unprefixed_registration_and_admin_routes_are_not_registered(caplog):
    with caplog.at_level(logging.WARNING, logger="httpx2"), TestClient(app) as client:
        registrations = client.get("/api/v1/registrations?status_filter=ALL")
        admins = client.get("/api/v1/admins")

    assert registrations.status_code == 404
    assert admins.status_code == 404
