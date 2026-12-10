"""PostgreSQL + RLS integration tests for complete PDF extraction and persistence.

Verifies physical vs extracted pages, persisted document_pages, document_paragraphs,
extracted_facts, knowledge_chunks (768-dim), and lifecycle status in the isolated
test PostgreSQL database under college_app_user.
"""

import uuid
from unittest.mock import AsyncMock, patch

import fitz
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.document import Document
from app.services.document_service import document_service
from app.services.storage_service import document_storage_service
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


def _build_eight_page_mixed_pdf() -> bytes:
    doc = fitz.open()
    for page_num in range(1, 9):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"Section {page_num}: Official Academic Policy & Hostel Guidelines.\n\n"
            f"Paragraph 1 on page {page_num} describes verified admission eligibility criteria "
            f"and semester registration schedules for enrolled students.",
        )
    content = doc.tobytes()
    doc.close()
    return content


@pytest.mark.asyncio
async def test_postgres_eight_page_pdf_persists_pages_paragraphs_facts_and_768_chunks():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")

    college_id = uuid.UUID(AIT_COLLEGE_ID)
    doc_id = uuid.uuid4()
    pdf_bytes = _build_eight_page_mixed_pdf()
    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    inserted = False

    try:
        async with admin_engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO public.documents
                        (id, college_id, original_filename, storage_path, mime_type,
                         file_size_bytes, total_pages, checksum_sha256, processing_status, category)
                    VALUES
                        (:id, :college_id, :filename, :storage_path, 'application/pdf',
                         :size, 8, :checksum, 'QUEUED', 'GENERAL')
                    """
                ),
                {
                    "id": doc_id,
                    "college_id": college_id,
                    "filename": "test_eight_page_regression.pdf",
                    "storage_path": f"{college_id}/{doc_id}.pdf",
                    "size": len(pdf_bytes),
                    "checksum": uuid.uuid4().hex + uuid.uuid4().hex,
                },
            )
            inserted = True

        with (
            patch.object(
                document_storage_service,
                "get_file_bytes",
                new_callable=AsyncMock,
                return_value=pdf_bytes,
            ),
            patch(
                "app.services.knowledge_service.embedding_service.get_embedding",
                new_callable=AsyncMock,
                return_value=[0.02] * 768,
            ),
            patch("app.services.knowledge_service.embedding_service.DIMENSION", 768),
            patch("app.services.knowledge_service.embedding_service.model_name", "gemini-embedding-001"),
        ):
            res = await document_service.execute_document_processing(
                document_id=doc_id,
                college_id=college_id,
            )

        assert res["success"] is True

        async with admin_engine.connect() as conn:
            doc_row = (
                await conn.execute(
                    text(
                        "SELECT total_pages, processing_status FROM public.documents WHERE id = :id"
                    ),
                    {"id": doc_id},
                )
            ).one()
            pages_count = await conn.scalar(
                text("SELECT COUNT(*) FROM public.document_pages WHERE document_id = :id AND college_id = :cid"),
                {"id": doc_id, "cid": college_id},
            )
            paragraphs_count = await conn.scalar(
                text("SELECT COUNT(*) FROM public.document_paragraphs WHERE document_id = :id"),
                {"id": doc_id},
            )
            facts_count = await conn.scalar(
                text("SELECT COUNT(*) FROM public.extracted_facts WHERE source_id = :id AND college_id = :cid"),
                {"id": doc_id, "cid": college_id},
            )
            chunks_count = await conn.scalar(
                text("SELECT COUNT(*) FROM public.knowledge_chunks WHERE source_id = :id AND college_id = :cid"),
                {"id": doc_id, "cid": college_id},
            )
            published_count = await conn.scalar(
                text(
                    "SELECT COUNT(*) FROM public.knowledge_chunks WHERE source_id = :id AND is_active = true"
                ),
                {"id": doc_id},
            )
            valid_dim_count = await conn.scalar(
                text(
                    "SELECT COUNT(*) FROM public.knowledge_chunks "
                    "WHERE source_id = :id AND vector_dims(embedding) = 768"
                ),
                {"id": doc_id},
            )

        assert doc_row.total_pages == 8
        assert doc_row.processing_status == "PENDING_REVIEW"
        assert pages_count == 8
        assert paragraphs_count >= 8
        assert facts_count >= 8
        assert chunks_count == 8
        assert valid_dim_count == 8
        assert published_count == 0
    finally:
        if inserted:
            async with admin_engine.begin() as conn:
                await conn.execute(
                    text("DELETE FROM public.knowledge_chunks WHERE source_id = :id"),
                    {"id": doc_id},
                )
                await conn.execute(
                    text("DELETE FROM public.extracted_facts WHERE source_id = :id"),
                    {"id": doc_id},
                )
                await conn.execute(
                    text("DELETE FROM public.document_paragraphs WHERE document_id = :id"),
                    {"id": doc_id},
                )
                await conn.execute(
                    text("DELETE FROM public.document_pages WHERE document_id = :id"),
                    {"id": doc_id},
                )
                await conn.execute(
                    text("DELETE FROM public.documents WHERE id = :id"),
                    {"id": doc_id},
                )
        await admin_engine.dispose()
