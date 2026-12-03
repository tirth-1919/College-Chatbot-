"""Database statement tests for atomic, durable Super Admin settings updates."""

from types import SimpleNamespace
import uuid

import pytest

from app.api.v1.super_admin import get_system_settings, update_system_settings
from app.schemas.super_admin import SystemSettingsUpdate


class _Result:
    def __init__(self, value=None):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Session:
    def __init__(self):
        self.statements = []
        self.added = []

    async def execute(self, statement):
        self.statements.append(statement)
        if len(self.statements) == 1:
            return _Result()
        return _Result({"maintenance_mode": True})

    def add(self, value):
        self.added.append(value)

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_settings_read_uses_database_and_default_values():
    session = _Session()
    response = await get_system_settings(SimpleNamespace(), session)

    assert response.data.allow_college_registration is True
    assert len(session.statements) == 1


@pytest.mark.asyncio
async def test_settings_update_uses_atomic_json_merge_and_writes_audit_log():
    session = _Session()
    admin = SimpleNamespace(id=uuid.uuid4())
    response = await update_system_settings(
        SystemSettingsUpdate(maintenance_mode=True), admin, session
    )

    statement = str(session.statements[0]).lower()
    assert "on conflict" in statement
    assert "system_settings.value || excluded.value" in statement
    assert response.data.maintenance_mode is True
    assert len(session.added) == 1
    assert session.added[0].action_type == "SYSTEM_SETTINGS_UPDATED"
