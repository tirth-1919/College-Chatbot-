import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import HTTPException

from app.api.v1.college_admin import (
    CollegeTenantContext,
    _unanswered_question_key,
    create_auto_faq_draft,
    propose_unanswered_question_answer,
    update_unanswered_question_status,
)
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeReview,
    UnansweredQuestionReview,
    UnansweredQuestionReviewHistory,
)
from app.schemas.college_admin import (
    AutoFaqDraftRequest,
    UnansweredQuestionAnswerRequest,
    UnansweredQuestionStatusRequest,
)
from app.services.rag_service import rag_service


def _ctx(review):
    college = SimpleNamespace(id=review.college_id, name="College")
    user = SimpleNamespace(id=uuid.uuid4())
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=review),
        execute=AsyncMock(), add=Mock(), flush=AsyncMock(), commit=AsyncMock(),
    )
    return CollegeTenantContext(college, session, user)


@pytest.mark.parametrize("question", [" What are the fees? ", "what   are the FEES?"])
def test_unanswered_review_key_is_stable_under_whitespace_and_case(question):
    assert _unanswered_question_key(question) == _unanswered_question_key("what are the fees?")


@pytest.mark.asyncio
async def test_review_status_change_is_tenant_scoped_and_audited():
    review = UnansweredQuestionReview(
        id=uuid.uuid4(), college_id=uuid.uuid4(), question_key="a" * 64,
        question_text="When is registration?", status="OPEN",
    )
    ctx = _ctx(review)
    result = await update_unanswered_question_status(
        review.id, UnansweredQuestionStatusRequest(status="IN_REVIEW", notes="Checking official notice"), ctx,
    )
    audit = next(obj for obj in ctx.session.add.call_args.args if isinstance(obj, UnansweredQuestionReviewHistory))
    assert result.data["status"] == "IN_REVIEW"
    assert audit.college_id == ctx.college.id
    assert audit.previous_status == "OPEN" and audit.new_status == "IN_REVIEW"
    assert audit.details["notes"] == "Checking official notice"
    ctx.session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_status_change_cannot_resolve_without_published_answer():
    review = UnansweredQuestionReview(
        id=uuid.uuid4(), college_id=uuid.uuid4(), question_key="b" * 64,
        question_text="What is the fee?", status="ANSWER_PROPOSED",
    )
    ctx = _ctx(review)
    with pytest.raises(ValueError):
        UnansweredQuestionStatusRequest(status="RESOLVED")
    review.status = "RESOLVED"
    ctx.session.scalar = AsyncMock(return_value=review)
    with pytest.raises(HTTPException) as error:
        await update_unanswered_question_status(
            review.id, UnansweredQuestionStatusRequest(status="OPEN"), ctx,
        )
    assert error.value.status_code == 409
    ctx.session.commit.assert_not_awaited()


def test_published_faq_citation_expands_to_its_real_evidence_sources():
    chunk = KnowledgeChunk(
        id=uuid.uuid4(), college_id=uuid.uuid4(), source_type="ADMIN_STRUCTURED",
        source_id=uuid.uuid4(), category="FAQ", heading="Admission documents",
        chunk_text="Submit the documents in the current notice.", status="PUBLISHED",
        is_active=True,
        chunk_metadata={"source_citations": [
            {"title": "admission-notice.pdf", "source_type": "PDF", "page_number": 4},
            {"title": "Admissions page", "source_type": "OFFICIAL_WEBSITE", "url": "https://college.example/admissions"},
        ]},
    )
    citations = rag_service.build_citations([(chunk, 0.91)])
    assert [item["title"] for item in citations] == ["admission-notice.pdf", "Admissions page"]
    assert [item["similarity_score"] for item in citations] == [0.91, 0.91]


@pytest.mark.asyncio
@pytest.mark.parametrize("evidence_available", [True, False])
async def test_rag_skips_faq_answer_when_cited_evidence_is_no_longer_published(evidence_available):
    college_id, source_id = uuid.uuid4(), uuid.uuid4()
    chunk = KnowledgeChunk(
        id=uuid.uuid4(), college_id=college_id, source_type="ADMIN_STRUCTURED",
        source_id=uuid.uuid4(), category="FAQ", heading="Question",
        chunk_text="Evidence grounded answer", status="PUBLISHED", is_active=True,
        embedding=[0.3] * 768,
        chunk_metadata={"review_question_id": str(uuid.uuid4()), "evidence_chunk_ids": [str(source_id)]},
    )
    candidate_result = Mock()
    candidate_result.all.return_value = [(chunk, 0.95)]
    evidence_result = Mock()
    evidence_chunk = KnowledgeChunk(
        id=source_id, college_id=college_id, source_type="PDF", source_id=uuid.uuid4(),
        category="ADMISSIONS", chunk_text="Current official evidence.",
        status="PUBLISHED", is_active=True, chunk_metadata={"original_filename": "notice.pdf"},
    )
    evidence_result.scalars.return_value.all.return_value = [evidence_chunk] if evidence_available else []
    session = SimpleNamespace(execute=AsyncMock(side_effect=[candidate_result, evidence_result]))
    with patch("app.services.rag_service.embedding_service.get_embedding", new=AsyncMock(return_value=[0.3] * 768)):
        retrieved = await rag_service._retrieve_candidate_chunks(college_id, "question", session, 0.7)
    assert bool(retrieved) is evidence_available


@pytest.mark.asyncio
async def test_answer_proposal_uses_only_same_college_published_evidence_and_stays_pending():
    college_id = uuid.uuid4()
    review = UnansweredQuestionReview(
        id=uuid.uuid4(), college_id=college_id, question_key="c" * 64,
        question_text="Which documents are required?", status="IN_REVIEW",
    )
    source = KnowledgeChunk(
        id=uuid.uuid4(), college_id=college_id, source_type="DOCUMENT", source_id=uuid.uuid4(),
        category="ADMISSIONS", chunk_text="Official admission notice evidence.",
        status="PUBLISHED", is_active=True, embedding=[0.1] * 768,
        chunk_metadata={"original_filename": "admission-notice.pdf"},
    )
    ctx = _ctx(review)
    source_result = Mock()
    source_result.scalars.return_value.all.return_value = [source]
    ctx.session.execute.return_value = source_result
    with patch("app.api.v1.college_admin.embedding_service.get_embedding", new=AsyncMock(return_value=[0.2] * 768)), patch(
        "app.api.v1.college_admin.rag_service.build_citations",
        return_value=[{"title": "admission-notice.pdf", "source_type": "PDF", "page_number": 1}],
    ):
        result = await propose_unanswered_question_answer(
            review.id,
            UnansweredQuestionAnswerRequest(
                answer_text="Applicants should submit the documents listed in the current notice.",
                source_chunk_ids=[source.id], notes="Checked the cited notice.",
            ),
            ctx,
        )
    chunk = next(obj for obj in ctx.session.add.call_args_list[0].args if isinstance(obj, KnowledgeChunk))
    history = next(obj for obj in ctx.session.add.call_args_list[1].args if isinstance(obj, UnansweredQuestionReviewHistory))
    assert result.data["knowledge_status"] == "PENDING_REVIEW"
    assert chunk.is_active is False and chunk.status == "PENDING_REVIEW"
    assert chunk.chunk_metadata["source_citations"][0]["title"] == "admission-notice.pdf"
    assert chunk.chunk_metadata["evidence_chunk_ids"] == [str(source.id)]
    assert review.status == "ANSWER_PROPOSED"
    assert history.action == "ANSWER_PROPOSED"
    ctx.session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_answer_proposal_rejects_unpublished_or_cross_tenant_evidence():
    review = UnansweredQuestionReview(
        id=uuid.uuid4(), college_id=uuid.uuid4(), question_key="d" * 64,
        question_text="Question?", status="IN_REVIEW",
    )
    ctx = _ctx(review)
    result = Mock()
    result.scalars.return_value.all.return_value = []
    ctx.session.execute.return_value = result
    with pytest.raises(HTTPException) as error:
        await propose_unanswered_question_answer(
            review.id,
            UnansweredQuestionAnswerRequest(answer_text="A grounded answer of sufficient length.", source_chunk_ids=[uuid.uuid4()]),
            ctx,
        )
    assert error.value.status_code == 422
    ctx.session.add.assert_not_called()
    ctx.session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_auto_faq_draft_is_inactive_pending_and_audited():
    college_id = uuid.uuid4()
    ctx = CollegeTenantContext(
        SimpleNamespace(id=college_id, name="College"),
        SimpleNamespace(
            execute=AsyncMock(),
            scalar=AsyncMock(return_value=None),
            add=Mock(),
            flush=AsyncMock(),
            commit=AsyncMock(),
        ),
        SimpleNamespace(id=uuid.uuid4()),
    )
    candidate = {
        "question_key": "e" * 64,
        "question_text": "When do admissions open?",
        "answer_text": "Admissions open in January according to the current notice.",
        "occurrence_count": 4,
        "evidence_chunk_ids": [str(uuid.uuid4())],
        "source_citations": [{"title": "Current notice"}],
    }

    with patch(
        "app.api.v1.college_admin.faq_drafting_service.list_candidates",
        new=AsyncMock(return_value=[candidate]),
    ), patch(
        "app.api.v1.college_admin.embedding_service.get_embedding",
        new=AsyncMock(return_value=[0.1] * 768),
    ):
        response = await create_auto_faq_draft(
            AutoFaqDraftRequest(question_key=candidate["question_key"]), ctx
        )

    chunk = next(
        call.args[0]
        for call in ctx.session.add.call_args_list
        if isinstance(call.args[0], KnowledgeChunk)
    )
    audit = next(
        call.args[0]
        for call in ctx.session.add.call_args_list
        if isinstance(call.args[0], KnowledgeReview)
    )
    assert response.data.status == "PENDING_REVIEW"
    assert chunk.is_active is False
    assert chunk.chunk_metadata["evidence_chunk_ids"] == candidate["evidence_chunk_ids"]
    assert audit.review_action == "AUTO_DRAFT_CREATED"
    assert audit.reviewed_by_user_id is None
    ctx.session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_auto_faq_draft_rejects_candidate_that_is_no_longer_current():
    ctx = CollegeTenantContext(
        SimpleNamespace(id=uuid.uuid4(), name="College"),
        SimpleNamespace(scalar=AsyncMock(), add=Mock(), commit=AsyncMock()),
        SimpleNamespace(id=uuid.uuid4()),
    )
    with patch(
        "app.api.v1.college_admin.faq_drafting_service.list_candidates",
        new=AsyncMock(return_value=[]),
    ):
        with pytest.raises(HTTPException) as error:
            await create_auto_faq_draft(
                AutoFaqDraftRequest(question_key="f" * 64), ctx
            )
    assert error.value.status_code == 404
    ctx.session.add.assert_not_called()
    ctx.session.commit.assert_not_awaited()

