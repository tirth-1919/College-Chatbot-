from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import uuid

import pytest

from app.models.knowledge import KnowledgeChunk, KnowledgeReview
from app.repositories.college_admin_repository import CollegeAdminRepository


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return self

    def all(self):
        return self.rows


@pytest.mark.asyncio
async def test_bulk_publish_only_selects_and_publishes_approved_embedded_chunks():
    college_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    approved = SimpleNamespace(
        id=uuid.uuid4(), status="APPROVED", is_active=False, embedding=[0.1, 0.2],
        chunk_metadata={},
    )
    session = MagicMock()
    session.execute = AsyncMock(return_value=_Rows([approved]))
    session.add = MagicMock()
    session.flush = AsyncMock()

    result = await CollegeAdminRepository(session).publish_approved_chunks(
        college_id, reviewer_id, source_type="WEBSITE"
    )

    query = session.execute.await_args.args[0]
    compiled = query.compile()
    sql = str(query).upper()
    assert "APPROVED" in {str(value).upper() for value in compiled.params.values()}
    assert "EMBEDDING IS NOT NULL" in sql
    assert approved.status == "PUBLISHED" and approved.is_active is True
    assert result == {"published_count": 1}
    audit = session.add.call_args.args[0]
    assert isinstance(audit, KnowledgeReview)
    assert audit.reviewed_by_user_id == reviewer_id
    assert audit.review_action == "PUBLISH"
