import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import ASGITransport, AsyncClient

from app.database.session import get_db
from app.dependencies.auth import require_super_admin
from app.main import app


@pytest.mark.asyncio
async def test_super_admin_creates_and_versions_literal_pattern(monkeypatch):
    admin_id = uuid.uuid4()
    pattern_key = uuid.uuid4()
    previous = SimpleNamespace(
        pattern_key=pattern_key,
        version=1,
        pattern_text="old literal phrase",
        is_active=False,
        created_by=admin_id,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    session = SimpleNamespace(
        add=MagicMock(),
        flush=AsyncMock(),
        execute=AsyncMock(
            return_value=SimpleNamespace(scalar_one_or_none=lambda: previous)
        ),
    )

    async def override_get_db():
        yield session

    app.dependency_overrides[require_super_admin] = lambda: SimpleNamespace(id=admin_id)
    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            created_response = await client.post(
                "/api/v1/super-admin/prompt-injection-patterns",
                json={"pattern_text": "  literal   phrase  "},
            )
            updated_response = await client.patch(
                f"/api/v1/super-admin/prompt-injection-patterns/{pattern_key}",
                json={"pattern_text": "new literal phrase", "is_active": True},
            )
    finally:
        app.dependency_overrides.pop(require_super_admin, None)
        app.dependency_overrides.pop(get_db, None)

    assert created_response.status_code == 201
    created = created_response.json()["data"]
    assert created["pattern_text"] == "literal phrase"
    assert created["version"] == 1
    assert created["is_active"] is False

    assert updated_response.status_code == 200
    updated = updated_response.json()["data"]
    assert updated["pattern_text"] == "new literal phrase"
    assert updated["version"] == 2
    assert updated["is_active"] is True
    revisions = [call.args[0] for call in session.add.call_args_list]
    assert [revision.version for revision in revisions if hasattr(revision, "pattern_key")] == [1, 2]
    assert any(
        getattr(revision, "action_type", None) == "PROMPT_INJECTION_PATTERN_VERSIONED"
        for revision in revisions
    )


@pytest.mark.asyncio
async def test_pattern_api_rejects_regex_control_characters_and_short_phrases():
    admin_id = uuid.uuid4()
    session = SimpleNamespace(add=MagicMock(), flush=AsyncMock())

    async def override_get_db():
        yield session

    app.dependency_overrides[require_super_admin] = lambda: SimpleNamespace(id=admin_id)
    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            short_response = await client.post(
                "/api/v1/super-admin/prompt-injection-patterns",
                json={"pattern_text": "ab"},
            )
            control_response = await client.post(
                "/api/v1/super-admin/prompt-injection-patterns",
                json={"pattern_text": "valid\x00phrase"},
            )
    finally:
        app.dependency_overrides.pop(require_super_admin, None)
        app.dependency_overrides.pop(get_db, None)

    assert short_response.status_code == 422
    assert control_response.status_code == 422
    session.add.assert_not_called()
