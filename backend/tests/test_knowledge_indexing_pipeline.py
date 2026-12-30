"""Focused tests for shared website/PDF knowledge indexing behavior."""

import uuid
import io
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fitz
from PIL import Image, ImageDraw
import pytest

from app.models.document import Document, DocumentPage, DocumentParagraph
from app.models.knowledge import ExtractedFact, KnowledgeChunk
from app.services.document_service import DocumentProcessingService
from app.services.html_extractor import parse_and_clean_html
from app.services.knowledge_service import KnowledgeService
from app.services.pdf_processor import PDFProcessor, format_table_cells_to_markdown
from app.services.ocr_service import ocr_engine
from app.services.pdf_validator import PDFValidationError, validate_pdf_file
from app.services.rag_service import RAGService


@pytest.fixture(autouse=True)
def isolate_pipeline_tests_from_managed_pattern_storage(monkeypatch):
    monkeypatch.setattr(
        "app.services.rag_service.find_managed_injection_match",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.services.rag_service.retrieve_approved_facts",
        AsyncMock(return_value=SimpleNamespace(matches=[], conflicts=[])),
    )


@pytest.fixture(autouse=True)
def isolate_pipeline_tests_from_managed_pattern_storage(monkeypatch):
    monkeypatch.setattr(
        "app.services.rag_service.find_managed_injection_match",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.services.rag_service.retrieve_approved_facts",
        AsyncMock(return_value=SimpleNamespace(matches=[], conflicts=[])),
    )


def _result_with_scalar(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    result.scalar_one.return_value = True
    return result


def _result_with_document_state(status, lease_owner, lease_active):
    result = MagicMock()
    result.one_or_none.return_value = SimpleNamespace(
        processing_status=status,
        lease_owner=lease_owner,
        lease_active=lease_active,
    )
    return result


def _result_with_rows(rows):
    result = MagicMock()
    result.scalars.return_value.all.return_value = rows
    result.all.return_value = rows
    return result


def test_html_extractor_preserves_heading_structure_in_stored_text():
    page = parse_and_clean_html(
        "<html><head><title>AIT Admissions</title></head><body>"
        "<main><h1>Admissions</h1><p>Applicants submit forms through the portal.</p>"
        "<h2>Required documents</h2><p>Submit transcripts and identity records.</p></main>"
        "</body></html>",
        "https://ait.example/admissions",
    )

    assert page.title == "AIT Admissions"
    assert "# Admissions" in page.cleaned_text
    assert "## Required documents" in page.cleaned_text
    assert "Applicants submit forms through the portal." in page.cleaned_text
    legacy_text = KnowledgeService._mark_plain_website_headings(
        "Admission Requirements for AIT\n\nApplicants submit forms through the portal."
    )
    assert "## Admission Requirements for AIT" in legacy_text


@pytest.mark.asyncio
async def test_document_indexing_uses_extracted_page_fields_and_stages_fact_and_chunk():
    college_id = uuid.uuid4()
    document_id = uuid.uuid4()
    document = SimpleNamespace(
        id=document_id,
        college_id=college_id,
        original_filename="AIT Prospectus.pdf",
        title="AIT Prospectus",
        processing_status="INDEXING",
    )
    page = SimpleNamespace(
        id=uuid.uuid4(),
        college_id=college_id,
        page_number=3,
        extracted_text=(
            "## Admission Requirements\n\n"
            "Applicants must submit the completed form with the required academic records."
        ),
        ocr_applied=False,
    )
    processed_chunk = SimpleNamespace(
        chunk_text="Applicants must submit the completed form with the required academic records.",
        content_hash="content-hash",
        category="ADMISSIONS",
        heading="Admission Requirements",
        metadata={
            "original_filename": document.original_filename,
            "document_title": document.title,
        },
    )
    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            _result_with_scalar(True),
            _result_with_document_state("INDEXING", "live-token", True),
            _result_with_scalar(document),
            _result_with_rows([page]),
            _result_with_rows([]),
            _result_with_scalar(None),
            SimpleNamespace(rowcount=1),
        ]
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    with (
        patch(
            "app.services.knowledge_service.chunker_service.chunk_content",
            return_value=[processed_chunk],
        ),
        patch(
            "app.services.knowledge_service.embedding_service.get_embedding",
            new=AsyncMock(return_value=[0.25] * 768),
        ),
    ):
        result = await KnowledgeService().process_document_pages(
            college_id=college_id,
            document_id=document_id,
            session=session,
            lease_token="live-token",
        )

    assert result == {
        "pages_processed": 1,
        "chunks_created": 1,
        "chunks_skipped": 0,
        "facts_created": 1,
    }
    staged = [call.args[0] for call in session.add.call_args_list]
    chunk = next(item for item in staged if isinstance(item, KnowledgeChunk))
    fact = next(item for item in staged if isinstance(item, ExtractedFact))
    assert chunk.college_id == college_id
    assert chunk.source_id == document_id
    assert chunk.source_type == "PDF"
    assert chunk.page_number == 3
    assert chunk.embedding is not None and len(chunk.embedding) == 768
    assert chunk.status == "PENDING_REVIEW"
    assert chunk.is_active is False
    assert chunk.chunk_metadata["original_filename"] == document.original_filename
    assert chunk.chunk_metadata["embedding_model"] == "gemini-embedding-001"
    assert fact.college_id == college_id
    assert fact.source_id == document_id
    assert fact.verification_status == "PENDING"
    fence_sql, fence_params = session.execute.await_args_list[-1].args
    assert "lease_owner=:lease_token" in str(fence_sql)
    assert "lease_expires_at > NOW()" in str(fence_sql)
    assert fence_params["lease_token"] == "live-token"
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_document_indexing_rolls_back_staged_results_after_lease_loss():
    college_id = uuid.uuid4()
    document_id = uuid.uuid4()
    document = SimpleNamespace(
        id=document_id,
        college_id=college_id,
        original_filename="AIT Prospectus.pdf",
        title="AIT Prospectus",
        processing_status="INDEXING",
    )
    page = SimpleNamespace(
        id=uuid.uuid4(),
        college_id=college_id,
        page_number=1,
        extracted_text=(
            "Applicants must submit the completed form with the required academic records."
        ),
        ocr_applied=False,
    )
    processed_chunk = SimpleNamespace(
        chunk_text="Applicants must submit the completed form with the required academic records.",
        content_hash="content-hash",
        category="ADMISSIONS",
        heading="Admission Requirements",
        metadata={},
    )
    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            _result_with_scalar(True),
            _result_with_document_state("INDEXING", "expired-token", True),
            _result_with_scalar(document),
            _result_with_rows([page]),
            _result_with_rows([]),
            _result_with_scalar(None),
            SimpleNamespace(rowcount=0),
        ]
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    with (
        patch(
            "app.services.knowledge_service.chunker_service.chunk_content",
            return_value=[processed_chunk],
        ),
        patch(
            "app.services.knowledge_service.embedding_service.get_embedding",
            new=AsyncMock(return_value=[0.25] * 768),
        ) as embed,
        patch(
            "app.services.knowledge_service.classifier_service.classify_text",
            return_value=("ADMISSIONS", None, None),
        ),
    ):
        with pytest.raises(RuntimeError, match="Document lease ownership was lost"):
            await KnowledgeService().process_document_pages(
                college_id=college_id,
                document_id=document_id,
                session=session,
                lease_token="expired-token",
            )

    embed.assert_awaited_once()
    assert session.add.call_count == 2
    fence_sql, fence_params = session.execute.await_args_list[-1].args
    assert "lease_owner=:lease_token" in str(fence_sql)
    assert fence_params["college_id"] == str(college_id)
    assert fence_params["document_id"] == str(document_id)
    assert fence_params["lease_token"] == "expired-token"
    session.commit.assert_not_awaited()
    session.rollback.assert_awaited_once()


def test_pdf_processor_extracts_real_page_text_headings_and_table_cells():
    source = fitz.open()
    page = source.new_page()
    page.insert_text((72, 72), "Admission Requirements", fontsize=20)
    page.insert_text((72, 110), "Applicants must submit the completed form.")
    page.insert_text((72, 130), "Required documents include transcripts and identification.")
    pdf_bytes = source.tobytes()
    source.close()

    extracted = PDFProcessor().process_pdf(
        file_bytes=pdf_bytes,
        original_filename="ait-prospectus.pdf",
        enable_ocr=False,
    )

    assert extracted["total_pages"] == 1
    assert extracted["pages"][0].page_number == 1
    assert "## Admission Requirements" in extracted["pages"][0].extracted_text
    assert "Required documents include transcripts" in extracted["pages"][0].extracted_text


def test_chunker_keeps_short_useful_subject_fragments():
    from app.services.chunking_service import chunker_service

    chunks = chunker_service.chunk_content(
        "CS101\n\nCredits: 2\n\nSemester 1",
        page_number=1,
        default_heading="Subject List",
    )

    assert len(chunks) == 1
    assert "CS101" in chunks[0].chunk_text
    assert "Credits: 2" in chunks[0].chunk_text
    assert "Semester 1" in chunks[0].chunk_text
    assert format_table_cells_to_markdown([["Program", "Seats"], ["Engineering", "60"]]).count("|") > 0


def test_short_table_page_is_valid_extraction_evidence():
    from app.services.document_service import DocumentProcessingService

    page = SimpleNamespace(
        extracted_text="",
        tables_markdown=["| Code | Subject |\n| --- | --- |\n| CS101 | Physics |"],
    )

    assert DocumentProcessingService._page_has_content(page) is True


def _pdf_with_pages(
    page_count: int,
    *,
    sparse_page: int | None = None,
    image_page: int | None = None,
) -> bytes:
    image_buffer = io.BytesIO()
    image = Image.new("RGB", (1000, 500), "white")
    ImageDraw.Draw(image).text((50, 50), "Scanned admission policy from an image page", fill="black")
    image.save(image_buffer, format="PNG")
    doc = fitz.open()
    for number in range(1, page_count + 1):
        page = doc.new_page()
        if number == image_page:
            page.insert_image(page.rect, stream=image_buffer.getvalue())
        elif number != sparse_page:
            page.insert_text(
                (72, 72),
                f"Page {number}: academic policy text with more than fifty characters for normal extraction.",
            )
    data = doc.tobytes()
    doc.close()
    return data


def test_pdf_processor_extracts_every_page_from_multipage_document():
    extracted = PDFProcessor().process_pdf(_pdf_with_pages(4), "multipage.pdf", enable_ocr=False)

    assert extracted["total_pages"] == 4
    assert [page.page_number for page in extracted["pages"]] == [1, 2, 3, 4]
    assert all(f"Page {number}:" in page.extracted_text for number, page in enumerate(extracted["pages"], 1))


def test_pdf_processor_ocr_extracts_scanned_page(monkeypatch):
    pdf_bytes = _pdf_with_pages(1, image_page=1)
    ocr_result = {"text": "Scanned admission policy recovered by OCR.", "confidence": 93.5}
    process_pixmap = MagicMock(return_value=ocr_result)
    monkeypatch.setattr(ocr_engine, "process_pixmap", process_pixmap)

    extracted = PDFProcessor().process_pdf(pdf_bytes, "scanned.pdf", enable_ocr=True)

    assert extracted["pages"][0].is_scanned is True
    assert extracted["pages"][0].ocr_applied is True
    assert extracted["pages"][0].ocr_confidence == 93.5
    assert extracted["ocr_applied"] is True
    assert "recovered by OCR" in extracted["pages"][0].extracted_text
    process_pixmap.assert_called_once()


def test_pdf_processor_ocr_only_scanned_pages_in_mixed_document(monkeypatch):
    pdf_bytes = _pdf_with_pages(2, image_page=2)
    process_pixmap = MagicMock(return_value={"text": "Image page OCR recovered policy details.", "confidence": 88})
    monkeypatch.setattr(ocr_engine, "process_pixmap", process_pixmap)

    extracted = PDFProcessor().process_pdf(pdf_bytes, "mixed.pdf", enable_ocr=True)

    assert extracted["pages"][0].ocr_applied is False
    assert extracted["pages"][1].ocr_applied is True
    assert "Page 1:" in extracted["pages"][0].extracted_text
    assert "Image page OCR recovered" in extracted["pages"][1].extracted_text
    process_pixmap.assert_called_once()


def test_pdf_processor_extracts_tables_and_preserves_text(monkeypatch):
    class FakePdf:
        pages = [SimpleNamespace(extract_tables=lambda: [[["Program", "Seats"], ["Engineering", "60"]]])]

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda _stream: FakePdf()))
    extracted = PDFProcessor().process_pdf(_pdf_with_pages(1), "table.pdf", enable_ocr=False)

    page = extracted["pages"][0]
    assert page.has_tables is True
    assert page.tables_markdown == ["| Program | Seats |\n| --- | --- |\n| Engineering | 60 |"]
    assert "Page 1:" in page.extracted_text
    assert "Engineering" in page.extracted_text


def test_pdf_validator_rejects_corrupt_pdf_with_valid_magic_header():
    with pytest.raises(PDFValidationError, match="Corrupted or malformed PDF"):
        validate_pdf_file(b"%PDF-1.7\\nthis is not a valid PDF object graph", "corrupt.pdf")


def test_pdf_processor_handles_large_multipage_pdf_within_supported_limit():
    extracted = PDFProcessor().process_pdf(_pdf_with_pages(32), "large.pdf", enable_ocr=False)

    assert extracted["total_pages"] == 32
    assert len(extracted["pages"]) == 32
    assert extracted["pages"][-1].page_number == 32


@pytest.mark.asyncio
async def test_document_processing_saves_ordered_paragraphs_and_indexes_before_review():
    college_id = uuid.uuid4()
    document_id = uuid.uuid4()
    document = SimpleNamespace(
        id=document_id,
        college_id=college_id,
        storage_path="isolated/test.pdf",
        original_filename="AIT Prospectus.pdf",
        processing_status="QUEUED",
    )
    extracted_page = SimpleNamespace(
        page_number=1,
        extracted_text=(
            "## Admissions\n\nApplicants must complete the admission application online.\n\n"
            "The original transcripts must be submitted during verification."
        ),
        is_scanned=False,
        ocr_applied=False,
        ocr_confidence=None,
        tables_markdown=[],
        has_tables=False,
        word_count=15,
        char_count=140,
    )
    initial_session = MagicMock()
    initial_session.get = AsyncMock(return_value=document)
    initial_session.scalar = AsyncMock(return_value=False)
    initial_session.execute = AsyncMock()
    initial_session.commit = AsyncMock()
    page_session = MagicMock()
    persisted_page = SimpleNamespace(page_number=1, id=uuid.uuid4())
    page_query_result = MagicMock()
    page_query_result.scalars.return_value.all.return_value = [persisted_page]
    page_session.execute = AsyncMock(return_value=page_query_result)
    page_session.scalar = AsyncMock(return_value=document_id)
    page_session.get = AsyncMock(return_value=document)
    page_session.commit = AsyncMock()
    verify_session = MagicMock()
    verify_session.execute = AsyncMock(return_value=page_query_result)
    verify_session.scalar = AsyncMock(return_value=3)
    verify_session.commit = AsyncMock()
    indexing_status_session = MagicMock()
    indexing_status_session.get = AsyncMock(return_value=document)
    indexing_status_session.scalar = AsyncMock(return_value=False)
    indexing_status_session.execute = AsyncMock()
    indexing_status_session.commit = AsyncMock()
    indexing_session = MagicMock()
    final_session = MagicMock()
    final_session.get = AsyncMock(return_value=document)
    final_session.execute = AsyncMock()
    final_session.commit = AsyncMock()
    sessions = [
        initial_session,
        page_session,
        verify_session,
        indexing_status_session,
        indexing_session,
        final_session,
    ]

    @asynccontextmanager
    async def isolated_tenant_session(**_kwargs):
        yield sessions.pop(0)

    with (
        patch("app.services.document_service.tenant_session", isolated_tenant_session),
        patch(
            "app.services.document_service.document_storage_service.get_file_bytes",
            new=AsyncMock(return_value=b"%PDF-isolated-bytes"),
        ),
        patch(
            "app.services.document_service.pdf_processor.process_pdf",
            return_value={
                "title": "AIT Prospectus",
                "total_pages": 1,
                "pages": [extracted_page],
                "ocr_applied": False,
            },
        ),
        patch(
            "app.services.knowledge_service.knowledge_service.process_document_pages",
            new=AsyncMock(
                return_value={
                    "chunks_created": 2,
                    "chunks_skipped": 0,
                    "facts_created": 2,
                }
            ),
        ) as index_document,
    ):
        result = await DocumentProcessingService().execute_document_processing(
            document_id=document_id,
            college_id=college_id,
        )

    assert result["success"] is True
    assert result["paragraphs_created"] == 3
    assert result["chunks_created"] == 2
    assert document.processing_status == "PENDING_REVIEW"
    saved_records = [call.args[0] for call in page_session.add.call_args_list]
    saved_page = next(record for record in saved_records if isinstance(record, DocumentPage))
    paragraphs = [record for record in saved_records if isinstance(record, DocumentParagraph)]
    assert saved_page.college_id == college_id
    assert [paragraph.paragraph_index for paragraph in paragraphs] == [0, 1, 2]
    assert "## Admissions" in paragraphs[0].paragraph_text
    index_document.assert_awaited_once()
    assert index_document.await_args.kwargs["college_id"] == college_id
    assert index_document.await_args.kwargs["document_id"] == document_id


@pytest.mark.asyncio
async def test_empty_pdf_extraction_marks_document_failed_not_reviewable():
    college_id = uuid.uuid4()
    document_id = uuid.uuid4()
    document = SimpleNamespace(
        id=document_id,
        college_id=college_id,
        storage_path="isolated/empty.pdf",
        original_filename="empty.pdf",
        processing_status="QUEUED",
    )
    initial_session = MagicMock()
    initial_session.get = AsyncMock(return_value=document)
    initial_session.scalar = AsyncMock(return_value=False)
    initial_session.execute = AsyncMock()
    initial_session.commit = AsyncMock()
    failed_session = MagicMock()
    failed_session.get = AsyncMock(return_value=document)
    failed_session.scalar = AsyncMock(return_value=False)
    failed_session.execute = AsyncMock()
    failed_session.commit = AsyncMock()
    sessions = [initial_session, failed_session]

    @asynccontextmanager
    async def isolated_tenant_session(**_kwargs):
        yield sessions.pop(0)

    with (
        patch("app.services.document_service.tenant_session", isolated_tenant_session),
        patch(
            "app.services.document_service.document_storage_service.get_file_bytes",
            new=AsyncMock(return_value=b"%PDF-isolated-bytes"),
        ),
        patch(
            "app.services.document_service.pdf_processor.process_pdf",
            return_value={
                "title": "Empty",
                "total_pages": 1,
                "pages": [SimpleNamespace(extracted_text="")],
                "ocr_applied": False,
            },
        ),
    ):
        result = await DocumentProcessingService().execute_document_processing(
            document_id=document_id,
            college_id=college_id,
        )

    assert result["success"] is False
    assert "no usable page evidence" in result["error"]
    assert document.processing_status == "FAILED"


@pytest.mark.asyncio
async def test_retrieval_keeps_published_chunks_isolated_by_college():
    ait_id = uuid.uuid4()
    rcti_id = uuid.uuid4()
    embedding = [1.0] + [0.0] * 767
    chunks = [
        KnowledgeChunk(
            college_id=ait_id,
            source_type="OFFICIAL_WEBSITE",
            source_id=uuid.uuid4(),
            chunk_text="AIT offers computer engineering programs.",
            embedding=embedding,
            status="PUBLISHED",
            is_active=True,
        ),
        KnowledgeChunk(
            college_id=rcti_id,
            source_type="OFFICIAL_WEBSITE",
            source_id=uuid.uuid4(),
            chunk_text="RCTI offers mechanical engineering programs.",
            embedding=embedding,
            status="PUBLISHED",
            is_active=True,
        ),
    ]

    async def execute_for_tenant(statement):
        compiled = statement.compile()
        bound_values = compiled.params.values()
        assert ["PUBLISHED"] in bound_values
        assert "is_active" in str(compiled)
        assert "<=>" in str(compiled)
        tenant = next(value for value in bound_values if value in (ait_id, rcti_id))
        return _result_with_rows(
            [
                (chunk, 1.0)
                for chunk in chunks
                if chunk.college_id == tenant
            ]
        )

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute_for_tenant)
    rag = RAGService()
    with patch(
        "app.services.rag_service.embedding_service.get_embedding",
        new=AsyncMock(return_value=embedding),
    ):
        ait_results = await rag.retrieve_relevant_chunks(ait_id, "engineering programs", session)
        rcti_results = await rag.retrieve_relevant_chunks(rcti_id, "engineering programs", session)

    assert len(ait_results) == len(rcti_results) == 1
    assert ait_results[0][0].college_id == ait_id
    assert "RCTI" not in ait_results[0][0].chunk_text
    assert rcti_results[0][0].college_id == rcti_id
    assert "AIT" not in rcti_results[0][0].chunk_text


@pytest.mark.asyncio
async def test_indexed_chunks_require_explicit_approval_and_publication():
    college_id = uuid.uuid4()
    chunk = KnowledgeChunk(
        college_id=college_id,
        source_type="PDF",
        source_id=uuid.uuid4(),
        chunk_text="A staged PDF chunk with enough content for administrator review.",
        status="PENDING_REVIEW",
        is_active=False,
    )
    session = MagicMock()
    session.execute = AsyncMock(return_value=_result_with_scalar(chunk))
    session.add = MagicMock()
    session.commit = AsyncMock()
    service = KnowledgeService()

    approved = await service.approve_chunk(college_id, chunk.id, None, None, session)
    assert approved is chunk
    assert chunk.status == "APPROVED"
    assert chunk.is_active is False

    published = await service.publish_chunk(college_id, chunk.id, None, session)
    assert published is chunk
    assert chunk.status == "PUBLISHED"
    assert chunk.is_active is True
    assert [item.review_action for item in (call.args[0] for call in session.add.call_args_list)] == [
        "APPROVE",
        "PUBLISH",
    ]


@pytest.mark.asyncio
async def test_answer_context_combines_cited_sources_and_uses_fallback_without_evidence():
    ait_id = uuid.uuid4()
    website = KnowledgeChunk(
        college_id=ait_id,
        source_type="OFFICIAL_WEBSITE",
        source_id=uuid.uuid4(),
        source_url="https://ait.example/admissions",
        heading="Admissions",
        chunk_text="AIT admission forms are submitted online.",
        chunk_metadata={"source_title": "Admissions"},
    )
    pdf = KnowledgeChunk(
        college_id=ait_id,
        source_type="PDF",
        source_id=uuid.uuid4(),
        page_number=4,
        heading="Admission Documents",
        chunk_text="The prospectus lists transcripts and identity documents.",
        chunk_metadata={"original_filename": "AIT Prospectus.pdf"},
    )
    rag = RAGService()
    ai_response = {
        "text": "AIT admission forms are submitted online. The prospectus lists transcripts and identity documents.",
        "provider": "GEMINI",
        "model": "test-model",
        "prompt_tokens": 1,
        "completion_tokens": 1,
    }
    captured_context = []

    async def capture_ai_response(**kwargs):
        captured_context.extend(kwargs["context_chunks"])
        response = dict(ai_response)
        response["text"] = " ".join(item["text"] for item in kwargs["context_chunks"])
        return response

    with (
        patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.ai_provider_service.generate_response", new=capture_ai_response),
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[(website, 0.9), (pdf, 0.85)])),
    ):
        combined = await rag.answer_question(
            college_id=ait_id,
            query=(
                "How do I apply online using the admission form, and which "
                "original transcripts and identity documents are required?"
            ),
            session=MagicMock(),
        )

    assert combined["answer_mode"] == "COLLEGE_KNOWLEDGE"
    assert [citation["source_name"] for citation in combined["source_citations"]] == [
        "Admissions",
        "AIT Prospectus.pdf",
    ]
    assert combined["source_citations"][0]["url"] == website.source_url
    assert combined["source_citations"][1]["page_number"] == 4
    assert "AIT Prospectus.pdf" in captured_context[1]["source_title"]

    for source_chunk, expected_source in ((website, "Admissions"), (pdf, "AIT Prospectus.pdf")):
        captured_context.clear()
        with (
            patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
            patch("app.services.rag_service.ai_provider_service.generate_response", new=capture_ai_response),
            patch.object(
                rag,
                "_retrieve_candidate_chunks",
                new=AsyncMock(return_value=[(source_chunk, 0.9)]),
            ),
        ):
            source_answer = await rag.answer_question(
                college_id=ait_id,
                query="Give me the admissions information.",
                session=MagicMock(),
            )
        assert source_answer["answer_mode"] == "COLLEGE_KNOWLEDGE"
        assert source_answer["source_citations"][0]["source_name"] == expected_source

    captured_context.clear()
    with (
        patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.settings.AI_GENERAL_ANSWERING_ENABLED", True),
        patch("app.services.rag_service.ai_provider_service.generate_response", new=capture_ai_response),
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
    ):
        fallback = await rag.answer_question(
            college_id=ait_id,
            query="What is the capital of France?",
            session=MagicMock(),
        )

    assert fallback["answer_mode"] == "GENERAL_AI"
    assert fallback["is_verified"] is False
    assert fallback["source_citations"] == []
