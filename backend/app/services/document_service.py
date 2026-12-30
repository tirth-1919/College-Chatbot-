"""Document Processing Pipeline Service.

Coordinates PDF upload validation, storage persistence, page deconstruction,
OCR execution, database recording, and duplicate detection.

All database sessions in this service use ``tenant_session()`` to ensure the
``app.current_college_id`` GUC is set before every query, activating
PostgreSQL RLS policies for the college tenant scope.
"""

from datetime import datetime, timezone
import asyncio
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import tenant_session
from app.models.document import Document, DocumentPage, DocumentParagraph
from app.services.pdf_processor import pdf_processor
from app.services.pdf_validator import PDFValidationError, validate_pdf_file
from app.services.storage_service import document_storage_service

logger = logging.getLogger("college_chatbot.document_service")


class DocumentProcessingService:
    """End-to-end pipeline service for institutional PDF documents."""

    @staticmethod
    def _split_paragraphs(page_text: str) -> List[str]:
        """Split extracted page text while retaining headings and table blocks."""
        return [
            paragraph.strip()
            for paragraph in re.split(r"\n\s*\n", page_text)
            if paragraph.strip()
        ]

    @staticmethod
    def _page_has_content(page: Any) -> bool:
        """Return whether extracted page text or table cells are reviewable."""
        page_text = (getattr(page, "extracted_text", None) or "").strip()
        raw_tables = getattr(page, "tables_markdown", None) or []
        if isinstance(raw_tables, str):
            raw_tables = [raw_tables]
        table_text = "\n".join(
            str(table).strip() for table in raw_tables if str(table).strip()
        )
        return bool(page_text or table_text)

    async def register_and_upload(
        self,
        college_id: uuid.UUID,
        user_id: Optional[uuid.UUID],
        file_bytes: bytes,
        original_filename: str,
        declared_mime_type: Optional[str] = "application/pdf",
        category: str = "GENERAL",
        description: Optional[str] = None,
    ) -> Tuple[Document, bool]:
        """Validates, stores, and registers a PDF document for asynchronous processing.

        Returns:
            Tuple of (Document model, is_duplicate boolean).
        """
        # 1. Strict File Validation & Magic Byte Check
        validation_res = validate_pdf_file(
            file_bytes=file_bytes,
            original_filename=original_filename,
            declared_mime_type=declared_mime_type,
        )

        checksum = validation_res["checksum_sha256"]
        total_pages = validation_res["total_pages"]
        clean_filename = validation_res["sanitized_filename"]
        file_size = validation_res["file_size_bytes"]

        doc_id: Optional[uuid.UUID] = None
        uploaded_path: Optional[str] = None
        try:
            async with tenant_session(college_id=college_id) as session:
                # 2. Check for duplicate upload in this college tenant
                query = select(Document).where(
                    Document.college_id == college_id,
                    Document.checksum_sha256 == checksum,
                )
                res = await session.execute(query)
                existing_doc = res.scalar_one_or_none()

                if existing_doc and existing_doc.processing_status != "DELETED":
                    logger.info(
                        "Duplicate document detected for college %s: checksum=%s",
                        college_id,
                        checksum,
                    )
                    return existing_doc, True

                # 3. Create document record with QUEUED status
                doc_id = uuid.uuid4()
                storage_path = document_storage_service.build_storage_path(college_id, doc_id)

                doc = Document(
                    id=doc_id,
                    college_id=college_id,
                    uploaded_by_user_id=user_id,
                    original_filename=clean_filename,
                    storage_path=storage_path,
                    mime_type="application/pdf",
                    file_size_bytes=file_size,
                    total_pages=total_pages,
                    checksum_sha256=checksum,
                    processing_status="QUEUED",
                    category=category or "GENERAL",
                    description=description,
                    created_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
                # Upload first so failed storage cannot leave document metadata.
                uploaded_path = await document_storage_service.upload_file(
                    college_id=college_id,
                    document_id=doc_id,
                    file_bytes=file_bytes,
                    mime_type="application/pdf",
                )
                session.add(doc)
                await session.flush()
                from app.services.durable_jobs import record_dispatch
                await record_dispatch(
                    session, college_id=college_id,
                    task_name="app.tasks.document_tasks.process_pdf_document_task",
                    args=[str(doc_id), str(college_id)], queue="documents",
                    dedupe_key=f"pdf:{doc_id}",
                )

            return doc, False
        except Exception:
            # A successful non-upsert upload created a new object at this
            # tenant-scoped path. The transaction context has rolled back by
            # the time control reaches here, so remove only that object.
            if uploaded_path and doc_id and document_storage_service.is_supabase_configured:
                expected_path = document_storage_service.build_storage_path(college_id, doc_id)
                if uploaded_path == expected_path:
                    try:
                        removed = await document_storage_service.delete_file(college_id, uploaded_path)
                        if not removed:
                            logger.error(
                                "Could not clean up newly uploaded Supabase object in bucket %s at %s",
                                document_storage_service.bucket_name,
                                uploaded_path,
                            )
                    except Exception:
                        logger.exception(
                            "Failed to clean up newly uploaded Supabase object in bucket %s at %s",
                            document_storage_service.bucket_name,
                            uploaded_path,
                        )
            raise

    async def execute_document_processing(
        self,
        document_id: uuid.UUID,
        college_id: uuid.UUID,
        lease_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Background execution unit: extracts pages, tables, and applies OCR where needed."""
        async with tenant_session(college_id=college_id) as session:
            if lease_token is None:
                from app.services.durable_jobs import lock_document_workflow

                await lock_document_workflow(session, college_id, document_id)
            doc = await session.get(Document, document_id)
            if not doc or doc.college_id != college_id:
                logger.error("Processing aborted: Document %s not found for tenant %s", document_id, college_id)
                return {"success": False, "error": "Document not found."}
            if lease_token:
                claimed = await session.execute(text("""
                    UPDATE documents SET processing_status='PROCESSING', updated_at=NOW()
                     WHERE id=:id AND college_id=:college_id AND lease_owner=:token
                       AND lease_expires_at > NOW()
                """), {"id": str(document_id), "college_id": str(college_id), "token": lease_token})
                if claimed.rowcount != 1:
                    raise RuntimeError("Document lease ownership was lost")
                await session.refresh(doc)
            else:
                active_lease = await session.scalar(text("""
                    SELECT EXISTS (
                        SELECT 1 FROM documents
                         WHERE id=:id AND college_id=:college_id
                           AND lease_owner IS NOT NULL AND lease_expires_at > NOW()
                    )
                """), {"id": str(document_id), "college_id": str(college_id)})
                if doc.processing_status == "COMPLETED" or active_lease:
                    raise RuntimeError("Document is no longer available for processing")
                doc.processing_status = "PROCESSING"
                doc.updated_at = datetime.now(timezone.utc)
            await session.commit()

        try:
            # 1. Fetch file bytes from storage
            file_bytes = await document_storage_service.get_file_bytes(college_id, doc.storage_path)

            # 2. Extract text, tables, and OCR
            extraction_res = await asyncio.to_thread(
                pdf_processor.process_pdf,
                file_bytes=file_bytes,
                original_filename=doc.original_filename,
                enable_ocr=True,
            )

            title = extraction_res["title"]
            total_pages = extraction_res["total_pages"]
            pages_list = extraction_res["pages"]
            ocr_applied = extraction_res["ocr_applied"]
            if not pages_list or not any(self._page_has_content(page) for page in pages_list):
                raise ValueError("PDF extraction produced no usable page evidence.")
            if total_pages and len(pages_list) != total_pages:
                raise ValueError(
                    f"Incomplete PDF extraction: extracted {len(pages_list)} of {total_pages} physical pages."
                )

            # 3. Save page records into database
            async with tenant_session(college_id=college_id) as session:
                from app.services.durable_jobs import lock_document_workflow

                await lock_document_workflow(session, college_id, document_id)
                if lease_token:
                    live_owner = await session.scalar(text("""
                        SELECT id FROM documents
                         WHERE id=:id AND college_id=:college_id AND lease_owner=:token
                           AND lease_expires_at > NOW()
                         FOR UPDATE
                    """), {"id": str(document_id), "college_id": str(college_id), "token": lease_token})
                    if not live_owner:
                        raise RuntimeError("Document lease ownership was lost")
                else:
                    live_owner = await session.scalar(text("""
                        SELECT id FROM documents
                         WHERE id=:id AND college_id=:college_id
                           AND processing_status <> 'COMPLETED'
                           AND (lease_owner IS NULL OR lease_expires_at IS NULL
                                OR lease_expires_at <= NOW())
                    """), {"id": str(document_id), "college_id": str(college_id)})
                    if not live_owner:
                        raise RuntimeError("Document is no longer available for processing")
                # Clear any existing pages if reprocessing
                await session.execute(
                    delete(DocumentPage).where(DocumentPage.document_id == document_id)
                )

                now = datetime.now(timezone.utc)
                for p in pages_list:
                    page_id = uuid.uuid4()
                    page_row = DocumentPage(
                        id=page_id,
                        document_id=document_id,
                        college_id=college_id,
                        page_number=p.page_number,
                        extracted_text=p.extracted_text,
                        is_scanned=p.is_scanned,
                        ocr_applied=p.ocr_applied,
                        ocr_confidence=p.ocr_confidence,
                        extraction_method="PYMUPDF+TESSERACT" if p.ocr_applied else "PYMUPDF",
                        tables_markdown=p.tables_markdown,
                        has_tables=p.has_tables,
                        word_count=p.word_count,
                        char_count=p.char_count,
                        processed_at=now,
                    )
                    session.add(page_row)
                    for paragraph_index, paragraph_text in enumerate(
                        self._split_paragraphs(p.extracted_text)
                    ):
                        session.add(
                            DocumentParagraph(
                                id=uuid.uuid4(),
                                page_id=page_id,
                                document_id=document_id,
                                paragraph_index=paragraph_index,
                                paragraph_text=paragraph_text,
                            )
                        )

                # Update document header
                doc_record = await session.get(Document, document_id)
                if doc_record:
                    if lease_token:
                        header_update = await session.execute(text("""
                            UPDATE documents
                               SET title=:title, total_pages=:total_pages, ocr_applied=:ocr_applied,
                                   extraction_method=:extraction_method, updated_at=NOW()
                             WHERE id=:id AND college_id=:college_id AND lease_owner=:token
                               AND lease_expires_at > NOW()
                        """), {"title": title, "total_pages": total_pages, "ocr_applied": ocr_applied,
                               "extraction_method": "PYMUPDF+TESSERACT" if ocr_applied else "PYMUPDF",
                               "id": str(document_id), "college_id": str(college_id), "token": lease_token})
                        if header_update.rowcount != 1:
                            raise RuntimeError("Document lease ownership was lost")
                    else:
                        doc_record.title = title
                        doc_record.total_pages = total_pages
                        doc_record.ocr_applied = ocr_applied
                        doc_record.extraction_method = "PYMUPDF+TESSERACT" if ocr_applied else "PYMUPDF"
                        doc_record.updated_at = now

                await session.commit()

                # Do not advance to INDEXING unless the page and paragraph rows
                # committed for every extracted page. This catches persistence
                # or tenant-scope mistakes before the next stage can succeed.
                async with tenant_session(college_id=college_id) as verify_session:
                    persisted_pages = list((await verify_session.execute(
                        select(DocumentPage)
                        .where(
                            DocumentPage.document_id == document_id,
                            DocumentPage.college_id == college_id,
                        )
                        .order_by(DocumentPage.page_number)
                    )).scalars().all())
                    expected_paragraphs = sum(
                        len(self._split_paragraphs(page.extracted_text)) for page in pages_list
                    )
                    persisted_paragraph_count = await verify_session.scalar(
                        select(func.count(DocumentParagraph.id)).where(
                            DocumentParagraph.document_id == document_id,
                            DocumentParagraph.page_id.in_([page.id for page in persisted_pages]),
                        )
                    )
                expected_page_numbers = list(range(1, total_pages + 1))
                actual_page_numbers = [page.page_number for page in persisted_pages]
                if actual_page_numbers != expected_page_numbers:
                    raise RuntimeError(
                        "Page persistence verification failed: expected page numbers "
                        f"{expected_page_numbers}, found {actual_page_numbers}."
                    )
                if int(persisted_paragraph_count or 0) != expected_paragraphs:
                    raise RuntimeError(
                        "Paragraph persistence verification failed: expected "
                        f"{expected_paragraphs}, found {int(persisted_paragraph_count or 0)}."
                    )

            # Keep extraction and indexing in one background job. Knowledge chunks
            # are staged for review; publication remains an explicit admin action.
            from app.services.knowledge_service import knowledge_service

            if lease_token:
                from app.tasks.document_tasks import _mark_document_processing_status
                if not await _mark_document_processing_status(document_id, college_id, lease_token, "INDEXING"):
                    raise RuntimeError("Document lease ownership was lost")
            else:
                async with tenant_session(college_id=college_id) as session:
                    from app.services.durable_jobs import lock_document_workflow

                    await lock_document_workflow(session, college_id, document_id)
                    doc_record = await session.get(Document, document_id)
                    active_lease = await session.scalar(text("""
                        SELECT EXISTS (
                            SELECT 1 FROM documents
                             WHERE id=:id AND college_id=:college_id
                               AND lease_owner IS NOT NULL AND lease_expires_at > NOW()
                        )
                    """), {"id": str(document_id), "college_id": str(college_id)})
                    if (
                        doc_record
                        and doc_record.processing_status != "COMPLETED"
                        and not active_lease
                    ):
                        doc_record.processing_status = "INDEXING"
                        doc_record.updated_at = datetime.now(timezone.utc)
                        await session.commit()
                    else:
                        raise RuntimeError("Document is no longer available for indexing")

            async with tenant_session(college_id=college_id) as session:
                indexing_result = await knowledge_service.process_document_pages(
                    college_id=college_id,
                    document_id=document_id,
                    session=session,
                    lease_token=lease_token,
                )
            if not indexing_result["chunks_created"] and not indexing_result["chunks_skipped"]:
                raise ValueError("PDF indexing produced no usable knowledge chunks.")

            if lease_token:
                from app.tasks.document_tasks import _mark_document_processing_status
                if not await _mark_document_processing_status(document_id, college_id, lease_token, "PENDING_REVIEW"):
                    raise RuntimeError("Document lease ownership was lost")
            else:
                async with tenant_session(college_id=college_id) as session:
                    from app.services.durable_jobs import lock_document_workflow

                    await lock_document_workflow(session, college_id, document_id)
                    doc_record = await session.get(Document, document_id)
                    if doc_record and doc_record.processing_status == "INDEXING":
                        doc_record.processing_status = "PENDING_REVIEW"
                        doc_record.failure_reason = None
                        doc_record.updated_at = datetime.now(timezone.utc)
                        await session.commit()

            logger.info(
                "Document %s reached review: pages=%s paragraphs=%s chunks_created=%s "
                "chunks_skipped=%s facts_created=%s OCR_applied=%s",
                document_id,
                total_pages,
                sum(len(self._split_paragraphs(page.extracted_text)) for page in pages_list),
                indexing_result["chunks_created"],
                indexing_result["chunks_skipped"],
                indexing_result.get("facts_created", 0),
                ocr_applied,
            )
            return {
                "success": True,
                "document_id": str(document_id),
                "total_pages": total_pages,
                "ocr_applied": ocr_applied,
                "paragraphs_created": sum(
                    len(self._split_paragraphs(page.extracted_text)) for page in pages_list
                ),
                "chunks_created": indexing_result["chunks_created"],
                "chunks_skipped": indexing_result["chunks_skipped"],
                "facts_created": indexing_result.get("facts_created", 0),
            }

        except Exception as exc:
            logger.error("Document processing failed for %s: %s", document_id, str(exc), exc_info=True)
            # A worker-owned attempt keeps PROCESSING and lets Celery retry it;
            # only direct/legacy invocations without a fencing token are
            # terminal here. This preserves the historical service contract
            # without prematurely marking retryable jobs FAILED.
            if lease_token is None:
                try:
                    async with tenant_session(college_id=college_id) as session:
                        from app.services.durable_jobs import lock_document_workflow

                        await lock_document_workflow(session, college_id, document_id)
                        failed_doc = await session.get(Document, document_id)
                        active_lease = await session.scalar(text("""
                            SELECT EXISTS (
                                SELECT 1 FROM documents
                                 WHERE id=:id AND college_id=:college_id
                                   AND lease_owner IS NOT NULL AND lease_expires_at > NOW()
                            )
                        """), {"id": str(document_id), "college_id": str(college_id)})
                        if (
                            failed_doc
                            and failed_doc.college_id == college_id
                            and failed_doc.processing_status != "COMPLETED"
                            and not active_lease
                        ):
                            failed_doc.processing_status = "FAILED"
                            failed_doc.failure_reason = str(exc)
                            failed_doc.updated_at = datetime.now(timezone.utc)
                            await session.commit()
                except Exception:
                    logger.exception("Could not mark direct document processing failure for %s", document_id)

            return {"success": False, "error": str(exc)}

    async def list_document_pages(
        self,
        college_id: uuid.UUID,
        document_id: uuid.UUID,
    ) -> List[DocumentPage]:
        """Retrieves page-by-page extracted text and OCR status with tenant isolation."""
        async with tenant_session(college_id=college_id) as session:
            # Check ownership
            doc = await session.get(Document, document_id)
            if not doc or doc.college_id != college_id:
                return []

            res = await session.execute(
                select(DocumentPage)
                .where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.page_number.asc())
            )
            return list(res.scalars().all())


# Singleton instance
document_service = DocumentProcessingService()

