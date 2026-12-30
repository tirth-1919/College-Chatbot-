"""End-to-end PDF persistence checks through the normal tenant app role."""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fitz
import pytest
from sqlalchemy import delete, text

from app.database.session import tenant_session
from app.models.document import Document
from app.models.knowledge import ExtractedFact, KnowledgeChunk
from app.services.document_service import document_service
from app.services.storage_service import document_storage_service
from tests.config import AIT_COLLEGE_ID, verify_safety_guard


def _persistence_pdf() -> bytes:
    doc = fitz.open()
    for number in range(1, 4):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"## Admissions policy {number}\nApplicants must submit academic transcripts and verified application forms before enrollment.",
        )
    content = doc.tobytes()
    doc.close()
    return content


@pytest.mark.asyncio
async def test_pdf_pipeline_persists_all_records_and_768d_vectors_with_app_role(monkeypatch):
    assert verify_safety_guard()["status"] == "SAFE"
    college_id = uuid.UUID(AIT_COLLEGE_ID)
    document_id = uuid.uuid4()
    pdf_bytes = _persistence_pdf()
    document = Document(
        id=document_id,
        college_id=college_id,
        original_filename="app-role-pdf-regression.pdf",
        storage_path=f"{college_id}/{document_id}.pdf",
        mime_type="application/pdf",
        file_size_bytes=len(pdf_bytes),
        total_pages=3,
        checksum_sha256=uuid.uuid4().hex + uuid.uuid4().hex,
        processing_status="QUEUED",
        category="GENERAL",
    )
    fake_pdfplumber_page = SimpleNamespace(
        extract_tables=lambda: [[["Program", "Seats"], ["Engineering", "60"]]]
    )

    class FakePdf:
        pages = [fake_pdfplumber_page] * 3

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setitem(__import__("sys").modules, "pdfplumber", SimpleNamespace(open=lambda _stream: FakePdf()))
    try:
        async with tenant_session(college_id=college_id) as session:
            session.add(document)

        with (
            patch.object(
                document_storage_service,
                "get_file_bytes",
                new=AsyncMock(return_value=pdf_bytes),
            ),
            patch(
                "app.services.knowledge_service.embedding_service.get_embedding",
                new=AsyncMock(return_value=[0.03125] * 768),
            ),
        ):
            result = await document_service.execute_document_processing(document_id, college_id)

        assert result["success"] is True
        async with tenant_session(college_id=college_id) as session:
            stored_doc = await session.get(Document, document_id)
            pages = await session.execute(
                text("SELECT page_number, has_tables, tables_markdown FROM document_pages WHERE document_id=:id ORDER BY page_number"),
                {"id": document_id},
            )
            paragraphs = await session.scalar(
                text("SELECT count(*) FROM document_paragraphs WHERE document_id=:id"),
                {"id": document_id},
            )
            facts = await session.scalar(
                text("SELECT count(*) FROM extracted_facts WHERE source_id=:id AND college_id=:cid"),
                {"id": document_id, "cid": college_id},
            )
            chunk_rows = (await session.execute(
                text("SELECT status, is_active, vector_dims(embedding) AS dimensions FROM knowledge_chunks WHERE source_id=:id AND college_id=:cid"),
                {"id": document_id, "cid": college_id},
            )).all()
            vector_index = await session.execute(
                text("SELECT indexdef FROM pg_indexes WHERE schemaname='public' AND indexname='idx_chunks_embedding_hnsw'")
            )

        assert stored_doc is not None and stored_doc.processing_status == "PENDING_REVIEW"
        stored_pages = pages.all()
        assert len(stored_pages) == 3
        assert all(row.has_tables and "Engineering" in str(row.tables_markdown) for row in stored_pages)
        assert paragraphs >= 3
        assert facts >= 1
        assert len(chunk_rows) >= 1
        assert all(row.dimensions == 768 for row in chunk_rows)
        assert all(row.status == "PENDING_REVIEW" and row.is_active is False for row in chunk_rows)
        assert "USING hnsw" in vector_index.scalar_one()
    finally:
        async with tenant_session(college_id=college_id) as session:
            await session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == document_id))
            await session.execute(delete(ExtractedFact).where(ExtractedFact.source_id == document_id))
            await session.execute(delete(Document).where(Document.id == document_id))
