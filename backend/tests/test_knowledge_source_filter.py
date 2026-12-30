"""Regression tests for tenant scoped knowledge source filtering."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.api.v1 import college_admin
from app.repositories.college_admin_repository import CollegeAdminRepository


@pytest.mark.asyncio
async def test_repository_filters_knowledge_by_tenant_and_source():
    college_id = uuid.uuid4()
    source_id = uuid.uuid4()
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    await CollegeAdminRepository(session).list_knowledge_chunks(
        college_id, source_id=source_id
    )

    statement = session.execute.await_args.args[0]
    sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
    assert f"knowledge_chunks.college_id = '{college_id.hex}'" in sql
    assert f"knowledge_chunks.source_id = '{source_id.hex}'" in sql


@pytest.mark.asyncio
async def test_knowledge_api_passes_source_id_to_repository():
    college_id = uuid.uuid4()
    source_id = uuid.uuid4()
    ctx = SimpleNamespace(
        college=SimpleNamespace(id=college_id),
        session=AsyncMock(),
    )

    with patch.object(college_admin, "CollegeAdminRepository") as repository_type:
        repository_type.return_value.list_knowledge_chunks = AsyncMock(return_value=[])
        response = await college_admin.list_knowledge_chunks(
            status_filter=None,
            source_type=None,
            source_id=source_id,
            category=None,
            search=None,
            limit=50,
            offset=0,
            ctx=ctx,
        )

    assert response.success is True
    repository_type.return_value.list_knowledge_chunks.assert_awaited_once_with(
        college_id,
        status=None,
        source_type=None,
        source_id=source_id,
        category=None,
        search=None,
        limit=50,
        offset=0,
    )
