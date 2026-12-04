"""Verify website-source inserts use the signed tenant RLS context."""

import uuid

import pytest

from app.database.session import AsyncSessionFactory, set_rls_context
from app.models.website import WebsiteSource
from tests.config import AIT_COLLEGE_ID, verify_safety_guard


@pytest.mark.asyncio
async def test_signed_tenant_context_allows_website_source_insert() -> None:
    assert verify_safety_guard()["status"] == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)

    async with AsyncSessionFactory() as session:
        try:
            await set_rls_context(
                session,
                college_id=college_id,
                user_id=None,
                is_super_admin=False,
            )
            session.add(
                WebsiteSource(
                    id=uuid.uuid4(),
                    college_id=college_id,
                    base_url="https://www.aitindia.in/",
                    max_depth=1,
                    max_pages=5,
                    crawl_frequency="WEEKLY",
                    is_active=False,
                )
            )
            await session.flush()
        finally:
            await session.rollback()
