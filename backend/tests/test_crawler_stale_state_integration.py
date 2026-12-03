"""Isolated DB verification for stale-page retirement; fixture text is synthetic."""
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.session import tenant_session
from app.models.knowledge import KnowledgeChunk
from app.models.user import User
from app.models.website import CrawlJob, WebsitePage, WebsiteSource
from app.services.crawler_service import crawler_service
from tests.config import AIT_COLLEGE_ID, ASYNC_ADMIN_URL, COLLEGE_ADMIN_EMAIL, verify_safety_guard


@pytest.mark.asyncio
async def test_fully_observed_crawl_marks_unseen_page_and_chunks_stale():
    assert verify_safety_guard()["status"] == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    engine = create_async_engine(ASYNC_ADMIN_URL)
    try:
        async with engine.connect() as connection:
            user_id = await connection.scalar(select(User.id).where(User.email == COLLEGE_ADMIN_EMAIL))
        assert user_id

        async with tenant_session(college_id=college_id, user_id=user_id) as session:
            # The source belongs to the existing isolated AIT test tenant. The
            # content row below is synthetic and is never approved or published.
            source = WebsiteSource(
                id=uuid.uuid4(), college_id=college_id, base_url="https://www.aitindia.in/",
                max_depth=1, max_pages=1, crawl_frequency="WEEKLY", is_active=False,
            )
            old_job_id, current_job_id, page_id, chunk_id = (uuid.uuid4() for _ in range(4))
            session.add_all([
                source,
                CrawlJob(id=old_job_id, college_id=college_id, source_id=source.id, status="COMPLETED"),
                CrawlJob(id=current_job_id, college_id=college_id, source_id=source.id, status="RUNNING"),
                WebsitePage(
                    id=page_id, college_id=college_id, source_id=source.id, crawl_job_id=old_job_id,
                    url=f"https://www.aitindia.in/phase19-test-fixture-{page_id}",
                    title="Synthetic stale-state fixture", content_hash=str(page_id).replace("-", "")[:64],
                    cleaned_text="Synthetic test fixture only; no institutional facts.", content_length=51,
                    http_status=200, is_stale=False,
                ),
                KnowledgeChunk(
                    id=chunk_id, college_id=college_id, source_type="OFFICIAL_WEBSITE", source_id=page_id,
                    category="OTHER", heading="Synthetic test fixture", chunk_text="Synthetic fixture only.",
                    chunk_metadata={"embedding_model": "gemini-embedding-001"}, status="PUBLISHED",
                    is_active=True,
                ),
            ])
            await session.flush()

            marked = await crawler_service._mark_pages_not_seen_stale(
                session, college_id, source.id, current_job_id
            )
            page = await session.get(WebsitePage, page_id)
            chunk = await session.get(KnowledgeChunk, chunk_id)
            assert marked == 1
            assert page.is_stale is True
            assert chunk.status == "STALE" and chunk.is_active is False

            await session.delete(chunk)
            await session.delete(page)
            await session.delete(source)
    finally:
        await engine.dispose()
