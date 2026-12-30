"""PostgreSQL integration tests for concurrent document indexing and approval."""

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.v1.college_admin import CollegeTenantContext, approve_document
from app.database.session import tenant_session
from app.models.document import Document, DocumentPage, DocumentParagraph
from app.models.knowledge import KnowledgeChunk
from app.services.durable_jobs import (
    claim_document_indexing,
    release_document_lease,
)
from app.services.knowledge_service import knowledge_service
from tests.config import (
    AIT_COLLEGE_ID,
    RCTI_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


_PAGE_TEXT = (
    "Applicants must submit the completed form with the required academic records."
)


async def _create_document(
    college_id: uuid.UUID,
    *,
    with_page: bool = True,
    with_staged_chunk: bool = False,
) -> tuple[uuid.UUID, str]:
    document_id = uuid.uuid4()
    content_hash = uuid.uuid4().hex * 2
    async with tenant_session(college_id=college_id) as session:
        session.add(Document(
            id=document_id,
            college_id=college_id,
            uploaded_by_user_id=None,
            original_filename="phase20-7-race.pdf",
            storage_path=f"phase20-7/{document_id}.pdf",
            mime_type="application/pdf",
            file_size_bytes=128,
            total_pages=1 if with_page else 0,
            checksum_sha256=uuid.uuid4().hex * 2,
            processing_status="PENDING_REVIEW",
            category="GENERAL",
        ))
        if with_page:
            page_id = uuid.uuid4()
            session.add(DocumentPage(
                id=page_id,
                document_id=document_id,
                college_id=college_id,
                page_number=1,
                extracted_text=_PAGE_TEXT,
            ))
            session.add(DocumentParagraph(
                id=uuid.uuid4(),
                page_id=page_id,
                document_id=document_id,
                paragraph_index=0,
                paragraph_text=_PAGE_TEXT,
            ))
        if with_staged_chunk:
            session.add(KnowledgeChunk(
                id=uuid.uuid4(),
                college_id=college_id,
                source_type="PDF",
                source_id=document_id,
                page_number=1,
                category="ADMISSIONS",
                content_hash=content_hash,
                chunk_text="Previously staged content",
                chunk_metadata={},
                embedding=[0.125] * 768,
                status="PENDING_REVIEW",
                is_active=False,
            ))
    return document_id, content_hash


async def _index_document(
    document_id: uuid.UUID,
    college_id: uuid.UUID,
    lease_token: str,
    embedding,
) -> dict:
    processed_chunk = SimpleNamespace(
        chunk_text=_PAGE_TEXT,
        content_hash=embedding.content_hash,
        category="ADMISSIONS",
        heading="Admission Requirements",
        source_url=None,
        page_number=1,
        metadata={},
    )
    with (
        patch(
            "app.services.knowledge_service.chunker_service.chunk_content",
            return_value=[processed_chunk],
        ),
        patch(
            "app.services.knowledge_service.embedding_service.get_embedding",
            new=embedding,
        ),
        patch(
            "app.services.knowledge_service.classifier_service.classify_text",
            return_value=("ADMISSIONS", None, None),
        ),
    ):
        async with tenant_session(college_id=college_id) as session:
            return await knowledge_service.process_document_pages(
                college_id=college_id,
                document_id=document_id,
                session=session,
                lease_token=lease_token,
            )


async def _approve(document_id: uuid.UUID, college_id: uuid.UUID):
    async with tenant_session(college_id=college_id) as session:
        context = CollegeTenantContext(
            SimpleNamespace(id=college_id),
            session,
            None,
        )
        with patch(
            "app.api.v1.college_admin.document_storage_service.get_signed_url",
            new=AsyncMock(return_value="https://example.test/signed"),
        ):
            return await approve_document(document_id, context)


async def _document_state(admin_engine, document_id, college_id):
    async with admin_engine.connect() as connection:
        result = await connection.execute(text("""
            SELECT processing_status, lease_owner, lease_expires_at
              FROM public.documents
             WHERE id=:document_id AND college_id=:college_id
        """), {"document_id": document_id, "college_id": college_id})
        return result.one_or_none()


async def _chunk_state(admin_engine, document_id, college_id):
    async with admin_engine.connect() as connection:
        result = await connection.execute(text("""
            SELECT status, is_active, chunk_text
              FROM public.knowledge_chunks
             WHERE source_id=:document_id AND college_id=:college_id
             ORDER BY created_at, id
        """), {"document_id": document_id, "college_id": college_id})
        return result.fetchall()


async def _cleanup_document(admin_engine, document_id, college_id):
    async with admin_engine.begin() as connection:
        await connection.execute(text("""
            DELETE FROM public.extracted_facts
             WHERE source_id=:document_id AND college_id=:college_id
        """), {"document_id": document_id, "college_id": college_id})
        await connection.execute(text("""
            DELETE FROM public.knowledge_chunks
             WHERE source_id=:document_id AND college_id=:college_id
        """), {"document_id": document_id, "college_id": college_id})
        await connection.execute(text("""
            DELETE FROM public.document_paragraphs
             WHERE document_id=:document_id
        """), {"document_id": document_id})
        await connection.execute(text("""
            DELETE FROM public.document_pages
             WHERE document_id=:document_id
        """), {"document_id": document_id})
        await connection.execute(text("""
            DELETE FROM public.documents
             WHERE id=:document_id AND college_id=:college_id
        """), {"document_id": document_id, "college_id": college_id})


@pytest.mark.asyncio
async def test_indexing_started_before_approval_cannot_commit_after_it():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, content_hash = await _create_document(
        college_id, with_staged_chunk=True
    )
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    token = await claim_document_indexing(document_id, college_id)
    assert token
    embedding_started = asyncio.Event()
    continue_indexing = asyncio.Event()

    async def delayed_embedding(_text):
        embedding_started.set()
        await asyncio.wait_for(continue_indexing.wait(), timeout=20)
        return [0.25] * 768

    delayed_embedding.content_hash = content_hash
    try:
        indexing = asyncio.create_task(
            _index_document(document_id, college_id, token, delayed_embedding)
        )
        await asyncio.wait_for(embedding_started.wait(), timeout=10)

        with pytest.raises(HTTPException) as approval_error:
            await _approve(document_id, college_id)
        assert approval_error.value.status_code == 409
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "INDEXING"
        chunks = await _chunk_state(admin_engine, document_id, college_id)
        assert [(row.status, row.is_active) for row in chunks] == [
            ("PENDING_REVIEW", False)
        ]

        continue_indexing.set()
        result = await asyncio.wait_for(indexing, timeout=20)
        assert result["chunks_created"] == 1
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "PENDING_REVIEW"
        chunks = await _chunk_state(admin_engine, document_id, college_id)
        assert [(row.status, row.is_active) for row in chunks] == [
            ("PENDING_REVIEW", False)
        ]

        await release_document_lease(document_id, college_id, token)
        await _approve(document_id, college_id)
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "COMPLETED"
        chunks = await _chunk_state(admin_engine, document_id, college_id)
        assert [(row.status, row.is_active) for row in chunks] == [
            ("PUBLISHED", True)
        ]
    finally:
        continue_indexing.set()
        if "indexing" in locals() and not indexing.done():
            await asyncio.gather(indexing, return_exceptions=True)
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_approval_rejects_a_claimed_indexing_lease_before_index_starts():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, _ = await _create_document(college_id, with_page=False)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        token = await claim_document_indexing(document_id, college_id)
        assert token
        with pytest.raises(HTTPException) as approval_error:
            await _approve(document_id, college_id)
        assert approval_error.value.status_code == 409
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "INDEXING"
        assert state.lease_owner == token
    finally:
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_stale_indexer_cannot_write_after_approval_is_rejected():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, content_hash = await _create_document(college_id)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        token = await claim_document_indexing(document_id, college_id)
        assert token
        async with admin_engine.begin() as connection:
            await connection.execute(text("""
                UPDATE public.documents
                   SET lease_expires_at=NOW() - INTERVAL '1 second'
                 WHERE id=:document_id AND college_id=:college_id
            """), {"document_id": document_id, "college_id": college_id})
        with pytest.raises(HTTPException) as approval_error:
            await _approve(document_id, college_id)
        assert approval_error.value.status_code == 409

        async def stale_embedding(_text):
            return [0.25] * 768

        stale_embedding.content_hash = content_hash
        with pytest.raises(RuntimeError, match="lease ownership was lost"):
            await _index_document(document_id, college_id, token, stale_embedding)

        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "INDEXING"
        assert await _chunk_state(admin_engine, document_id, college_id) == []
    finally:
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_normal_approval_publishes_all_staged_chunks():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, _ = await _create_document(
        college_id, with_page=True, with_staged_chunk=True
    )
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        await _approve(document_id, college_id)
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "COMPLETED"
        chunks = await _chunk_state(admin_engine, document_id, college_id)
        assert [(row.status, row.is_active) for row in chunks] == [
            ("PUBLISHED", True)
        ]
    finally:
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_approval_rejects_completed_upload_with_no_pages_or_chunks():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, _ = await _create_document(college_id, with_page=False)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        with pytest.raises(HTTPException) as approval_error:
            await _approve(document_id, college_id)
        assert approval_error.value.status_code == 409
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "PENDING_REVIEW"
        assert await _chunk_state(admin_engine, document_id, college_id) == []
    finally:
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_normal_indexing_stages_chunks_when_approval_has_not_occurred():
    assert verify_safety_guard().get("status") == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id, content_hash = await _create_document(college_id)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        token = await claim_document_indexing(document_id, college_id)
        assert token

        async def successful_embedding(_text):
            return [0.25] * 768

        successful_embedding.content_hash = content_hash
        result = await _index_document(
            document_id, college_id, token, successful_embedding
        )
        assert result["chunks_created"] == 1
        state = await _document_state(admin_engine, document_id, college_id)
        assert state.processing_status == "PENDING_REVIEW"
        chunks = await _chunk_state(admin_engine, document_id, college_id)
        assert [(row.status, row.is_active) for row in chunks] == [
            ("PENDING_REVIEW", False)
        ]
        await release_document_lease(document_id, college_id, token)
    finally:
        await _cleanup_document(admin_engine, document_id, college_id)
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_document_indexing_and_approval_remain_tenant_isolated():
    assert verify_safety_guard().get("status") == "SAFE"
    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    rcti_id = uuid.UUID(RCTI_COLLEGE_ID)
    document_id, _ = await _create_document(ait_id, with_page=False)
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        assert await claim_document_indexing(document_id, rcti_id) is None
        with pytest.raises(HTTPException) as approval_error:
            await _approve(document_id, rcti_id)
        assert approval_error.value.status_code == 404
        state = await _document_state(admin_engine, document_id, ait_id)
        assert state.processing_status == "PENDING_REVIEW"
        assert state.lease_owner is None
    finally:
        await _cleanup_document(admin_engine, document_id, ait_id)
        await admin_engine.dispose()
