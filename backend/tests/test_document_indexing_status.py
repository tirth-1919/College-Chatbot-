from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_document_processing_persists_indexing_and_review_states():
    from app.models.document import Document
    from app.services.document_service import document_service
    from app.services.knowledge_service import knowledge_service

    college_id = uuid.uuid4()
    document_id = uuid.uuid4()
    document = SimpleNamespace(
        id=document_id,
        college_id=college_id,
        storage_path=f"{college_id}/{document_id}.pdf",
        original_filename="catalog.pdf",
        processing_status="QUEUED",
        failure_reason=None,
    )
    page = SimpleNamespace(
        page_number=1,
        extracted_text="Admissions are open from January through March for all programs.",
        is_scanned=False,
        ocr_applied=False,
        ocr_confidence=None,
        tables_markdown=None,
        has_tables=False,
        word_count=10,
        char_count=65,
    )
    session = MagicMock()
    session.get = AsyncMock(return_value=document)
    persisted_page = SimpleNamespace(page_number=1, id=uuid.uuid4())
    page_result = MagicMock()
    page_result.scalars.return_value.all.return_value = [persisted_page]
    session.execute = AsyncMock(return_value=page_result)
    session.scalar = AsyncMock(side_effect=[False, document_id, 1, False])
    session.commit = AsyncMock()
    session.add = MagicMock()

    class TenantSession:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_):
            return False

    async def index_document(**_kwargs):
        assert document.processing_status == "INDEXING"
        return {"chunks_created": 1, "chunks_skipped": 0}

    with (
        patch("app.services.document_service.tenant_session", return_value=TenantSession()),
        patch(
            "app.services.document_service.document_storage_service.get_file_bytes",
            new_callable=AsyncMock,
            return_value=b"pdf",
        ),
        patch(
            "app.services.document_service.pdf_processor.process_pdf",
            return_value={
                "title": "Catalog",
                "total_pages": 1,
                "pages": [page],
                "ocr_applied": False,
            },
        ),
        patch.object(
            knowledge_service,
            "process_document_pages",
            new=AsyncMock(side_effect=index_document),
        ),
    ):
        result = await document_service.execute_document_processing(document_id, college_id)

    assert result["success"] is True
    assert document.processing_status == "PENDING_REVIEW"
    assert session.commit.await_count == 4
    session.get.assert_awaited_with(Document, document_id)
