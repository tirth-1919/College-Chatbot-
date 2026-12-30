"""Regression tests modeled on the 8-page AIT institutional PDF case.

Verifies physical vs extracted page counts, page/paragraph/fact persistence,
document-to-chunk relationships, 768-dim Gemini embeddings, and lifecycle status
without touching any production database or document records.
"""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
import pytest

from app.models.document import Document, DocumentPage, DocumentParagraph
from app.models.knowledge import ExtractedFact, KnowledgeChunk
from app.services.document_service import document_service
from app.services.knowledge_service import knowledge_service, _is_valid_embedding
from app.services.pdf_processor import pdf_processor
from app.services.storage_service import document_storage_service


def _build_eight_page_pdf_bytes() -> bytes:
    doc = fitz.open()
    for page_num in range(1, 9):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"AIT Institutional Knowledge Page {page_num}. "
            f"Official academic department, campus, and admission policy details for section {page_num}.",
        )
    content = doc.tobytes()
    doc.close()
    return content


def test_eight_page_pdf_extracts_all_physical_pages():
    pdf_bytes = _build_eight_page_pdf_bytes()
    result = pdf_processor.process_pdf(
        file_bytes=pdf_bytes,
        original_filename="AIT_Institutional_Knowledge_Document_No_Fees.pdf",
        enable_ocr=False,
    )

    assert result["total_pages"] == 8
    assert len(result["pages"]) == 8
    assert [p.page_number for p in result["pages"]] == list(range(1, 9))
    assert all(len(p.extracted_text.strip()) >= 40 for p in result["pages"])


@pytest.mark.asyncio
async def test_incomplete_page_extraction_is_rejected_and_never_marked_pending_review():
    college_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    doc = Document(
        id=doc_id,
        college_id=college_id,
        uploaded_by_user_id=uuid.uuid4(),
        original_filename="AIT_Institutional_Knowledge_Document_No_Fees.pdf",
        storage_path=f"{college_id}/{doc_id}.pdf",
        mime_type="application/pdf",
        file_size_bytes=44803,
        total_pages=8,
        checksum_sha256="b" * 64,
        processing_status="QUEUED",
        category="GENERAL",
    )

    mock_session = AsyncMock()
    mock_session.get = AsyncMock(return_value=doc)
    mock_session.scalar = AsyncMock(return_value=False)

    mock_ctx = AsyncMock()
    mock_ctx.__aenter__ = AsyncMock(return_value=mock_session)
    mock_ctx.__aexit__ = AsyncMock(return_value=False)

    partial_pages = pdf_processor.process_pdf(
        file_bytes=_build_eight_page_pdf_bytes(),
        original_filename="AIT_Institutional_Knowledge_Document_No_Fees.pdf",
        enable_ocr=False,
    )["pages"][:3]

    with (
        patch("app.services.document_service.tenant_session", return_value=mock_ctx),
        patch("app.services.durable_jobs.lock_document_workflow", new_callable=AsyncMock),
        patch.object(document_storage_service, "get_file_bytes", new_callable=AsyncMock, return_value=b"%PDF-1.4"),
        patch.object(
            pdf_processor,
            "process_pdf",
            return_value={
                "title": "AIT Institutional Knowledge",
                "total_pages": 8,
                "pages": partial_pages,
                "ocr_applied": False,
            },
        ),
    ):
        res = await document_service.execute_document_processing(
            document_id=doc_id,
            college_id=college_id,
        )

    assert res["success"] is False
    assert "Incomplete PDF extraction" in res["error"]
    assert doc.processing_status != "COMPLETED"
    assert doc.processing_status != "PENDING_REVIEW"


@pytest.mark.asyncio
async def test_process_document_pages_validates_768_dim_embeddings_and_persists_facts_and_chunks():
    college_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    doc = Document(
        id=doc_id,
        college_id=college_id,
        uploaded_by_user_id=uuid.uuid4(),
        original_filename="AIT_Institutional_Knowledge_Document_No_Fees.pdf",
        storage_path=f"{college_id}/{doc_id}.pdf",
        mime_type="application/pdf",
        file_size_bytes=44803,
        total_pages=8,
        checksum_sha256="c" * 64,
        processing_status="INDEXING",
        category="GENERAL",
    )
    pages = [
        DocumentPage(
            id=uuid.uuid4(),
            document_id=doc_id,
            college_id=college_id,
            page_number=n,
            extracted_text=(
                f"Page {n} official AIT department overview and accredited curriculum details "
                f"with sufficient length for structured fact and chunk extraction."
            ),
            is_scanned=False,
            ocr_applied=False,
            extraction_method="PYMUPDF",
            word_count=20,
            char_count=140,
        )
        for n in range(1, 9)
    ]

    added_objects = []
    mock_session = AsyncMock()
    mock_session.add = MagicMock(side_effect=lambda obj: added_objects.append(obj))
    mock_session.commit = AsyncMock()
    mock_session.rollback = AsyncMock()

    doc_state_res = MagicMock()
    doc_state_res.one_or_none.return_value = MagicMock(
        processing_status="INDEXING",
        lease_owner=None,
        lease_active=False,
    )
    empty_res = MagicMock()
    empty_res.all.return_value = []
    empty_res.scalar_one_or_none.return_value = None
    empty_res.rowcount = 1
    doc_res = MagicMock()
    doc_res.scalar_one_or_none.return_value = doc
    pages_res = MagicMock()
    pages_scalars = MagicMock()
    pages_scalars.all.return_value = pages
    pages_res.scalars.return_value = pages_scalars

    mock_session.execute = AsyncMock(side_effect=[doc_state_res, doc_res, pages_res, empty_res] + [empty_res] * 20)

    with (
        patch("app.services.durable_jobs.lock_document_workflow", new_callable=AsyncMock),
        patch("app.services.knowledge_service.embedding_service") as mock_emb,
    ):
        mock_emb.DIMENSION = 768
        mock_emb.model_name = "gemini-embedding-001"
        mock_emb.get_embedding = AsyncMock(return_value=[0.01] * 768)

        result = await knowledge_service.process_document_pages(
            college_id=college_id,
            document_id=doc_id,
            session=mock_session,
        )

    assert result["chunks_created"] == 8
    assert result["facts_created"] == 8
    facts = [o for o in added_objects if isinstance(o, ExtractedFact)]
    chunks = [o for o in added_objects if isinstance(o, KnowledgeChunk)]
    assert len(facts) == 8
    assert len(chunks) == 8
    assert all(c.source_id == doc_id and c.college_id == college_id for c in chunks)
    assert all(c.status == "PENDING_REVIEW" and c.is_active is False for c in chunks)
    assert all(len(c.embedding) == 768 for c in chunks)
    assert _is_valid_embedding([0.01] * 768) is True
    assert _is_valid_embedding([0.01] * 512) is False


@pytest.mark.asyncio
async def test_invalid_embedding_fails_indexing_without_committing_a_chunk():
    college_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    document = Document(
        id=doc_id, college_id=college_id, uploaded_by_user_id=None,
        original_filename="short-subject-list.pdf", storage_path="test/doc.pdf",
        mime_type="application/pdf", file_size_bytes=100, total_pages=1,
        checksum_sha256="d" * 64, processing_status="INDEXING", category="GENERAL",
    )
    page = DocumentPage(
        id=uuid.uuid4(), document_id=doc_id, college_id=college_id,
        page_number=1, extracted_text="Subject List\n\nCS101\n\nCredits: 2",
    )
    processed_chunk = type("Chunk", (), {
        "chunk_text": "Subject List and course details are listed for the academic term.",
        "content_hash": "invalid-vector-fixture",
        "category": "ACADEMICS",
        "heading": "Subject List",
        "source_url": None,
        "page_number": 1,
        "metadata": {},
    })()
    state_result = MagicMock()
    state_result.one_or_none.return_value = MagicMock(
        processing_status="INDEXING", lease_owner=None, lease_active=False,
    )
    document_result = MagicMock()
    document_result.scalar_one_or_none.return_value = document
    pages_result = MagicMock()
    pages_result.scalars.return_value.all.return_value = [page]
    empty_result = MagicMock()
    empty_result.all.return_value = []
    empty_result.scalar_one_or_none.return_value = None
    session = AsyncMock()
    session.execute = AsyncMock(side_effect=[
        state_result, document_result, pages_result, empty_result, empty_result,
    ])
    added = []
    session.add = MagicMock(side_effect=added.append)

    with (
        patch("app.services.durable_jobs.lock_document_workflow", new_callable=AsyncMock),
        patch("app.services.knowledge_service.chunker_service.chunk_content", return_value=[processed_chunk]),
        patch("app.services.knowledge_service.classifier_service.classify_text", return_value=("ACADEMICS", None, None)),
        patch("app.services.knowledge_service.embedding_service") as embeddings,
    ):
        embeddings.DIMENSION = 768
        embeddings.model_name = "gemini-embedding-001"
        embeddings.get_embedding = AsyncMock(return_value=[0.1] * 512)
        with pytest.raises(RuntimeError, match="invalid dimension"):
            await knowledge_service.process_document_pages(
                college_id=college_id, document_id=doc_id, session=session,
            )

    assert not any(isinstance(item, KnowledgeChunk) for item in added)
    session.commit.assert_not_awaited()
