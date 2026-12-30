import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.models.academic import AcademicCourse, AcademicFee, CollegeGalleryImage
from app.models.college import College
from app.models.document import Document
from app.models.knowledge import ExtractedFact
from app.services.academic_service import answer_structured_question
from app.services.multilingual_config import multilingual_config
from app.services.question_intent_service import classify_question
from app.services.rag_service import RAGService
from app.services.structured_fact_service import retrieve_approved_facts
from app.services.content_eligibility import is_chunk_retrieval_eligible


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows

    def scalar_one_or_none(self):
        return self.rows[0] if self.rows else None


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return _Scalars(self.rows)

    def all(self):
        return self.rows

    def scalar_one_or_none(self):
        return self.rows[0] if self.rows else None


class _Session:
    def __init__(self, college_id, courses=(), fees=(), facts=(), college=None, images=(), documents=()):
        self.college_id = college_id
        self.courses = courses
        self.fees = fees
        self.facts = facts
        self.college = college
        self.images = images
        self.documents = documents
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        entity = statement.column_descriptions[0].get("entity")
        if entity is AcademicCourse:
            return _Result(self.courses)
        if entity is AcademicFee:
            return _Result(self.fees)
        if entity is ExtractedFact:
            return _Result([
                fact for fact in self.facts
                if fact.college_id == self.college_id
                and fact.verification_status == "ADMIN_VERIFIED"
            ])
        if entity is College:
            return _Result([self.college] if self.college else [])
        if entity is CollegeGalleryImage:
            return _Result(self.images)
        if entity is Document:
            return _Result(self.documents)
        return _Result([])

    async def scalar(self, statement):
        return getattr(self.college, "name", None)


def _fact(college_id, key, value, *, status="ADMIN_VERIFIED", category="FEES"):
    return ExtractedFact(
        id=uuid.uuid4(),
        college_id=college_id,
        source_type="ADMIN_STRUCTURED",
        source_id=college_id,
        category=category,
        fact_key=key,
        fact_value=value,
        verification_status=status,
    )


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("What is the admission process?", "admission_process"),
        ("What courses are offered?", "course_list"),
        ("BCA admission eligibility", "admission_eligibility"),
        ("Which documents are required for admission?", "admission_documents"),
        ("When is the admission deadline?", "admission_dates"),
        ("Does AIT have hostel facilities?", "facility"),
        ("What is available in the library?", "facility"),
        ("Show me photos of the library", "image"),
        ("BCA ni fees ketli chhe?", "fee"),
        ("AIT ni admission process shu chhe?", "admission_process"),
        ("AIT में BCA की फीस कितनी है?", "fee"),
        ("कॉलेज में एडमिशन कैसे लें?", "admission_process"),
        ("कॉलेज की आधिकारिक वेबसाइट क्या है?", "contact"),
        ("કોલેજની સત્તાવાર વેબસાઇટ શું છે?", "contact"),
    ],
)
def test_question_intents_separate_facts_from_images_and_course_lists(query, expected):
    assert classify_question(query) == expected


def test_romanized_gujarati_is_detected_as_gujarati():
    assert multilingual_config.detect_language("AIT ni admission process shu chhe?") == "gu"
    assert multilingual_config.detect_language("BCA ni fees ketli chhe?") == "gu"


@pytest.mark.asyncio
async def test_fee_fact_fallback_returns_semester_and_annual_amounts_with_citation():
    college_id = uuid.uuid4()
    fact = _fact(
        college_id,
        "BCA Fee",
        "BCA fees are ₹25,000 per semester and ₹50,000 annually.",
    )
    session = _Session(college_id, facts=[fact])

    answer = await answer_structured_question(session, college_id, "BCA ni fees ketli chhe?")

    assert answer["is_verified"] is True
    assert "ચકાસાયેલ ફી" in answer["message_text"]
    assert "₹25,000.00" in answer["message_text"]
    assert "₹50,000.00" in answer["message_text"]
    assert answer["source_citations"][0]["fact_id"] == str(fact.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "amount"),
    [
        ("BCA semester fee", "₹25,000.00"),
        ("BCA annual fee", "₹50,000.00"),
    ],
)
async def test_fee_fact_respects_requested_fee_period(query, amount):
    college_id = uuid.uuid4()
    fact = _fact(college_id, "BCA Fee", "₹25,000 per semester; ₹50,000 annual.")
    answer = await answer_structured_question(
        _Session(college_id, facts=[fact]), college_id, query
    )

    assert amount in answer["message_text"]
    assert answer["is_verified"] is True


@pytest.mark.asyncio
async def test_hindi_fee_query_uses_the_same_approved_fact_path():
    college_id = uuid.uuid4()
    fact = _fact(college_id, "BCA Fee", "₹25,000 per semester and ₹50,000 annually.")
    answer = await answer_structured_question(
        _Session(college_id, facts=[fact]),
        college_id,
        "AIT में BCA की फीस कितनी है?",
    )

    assert answer["is_verified"] is True
    assert "सत्यापित फीस" in answer["message_text"]
    assert "₹25,000.00" in answer["message_text"]
    assert "₹50,000.00" in answer["message_text"]


@pytest.mark.asyncio
async def test_conflicting_approved_fee_facts_are_not_arbitrarily_selected():
    college_id = uuid.uuid4()
    facts = [
        _fact(college_id, "BCA Fee", "₹25,000 per semester"),
        _fact(college_id, "BCA Fee", "₹28,000 per semester"),
    ]
    answer = await answer_structured_question(
        _Session(college_id, facts=facts), college_id, "BCA semester fee"
    )

    assert answer["is_verified"] is False
    assert "disagree" in answer["message_text"].lower()
    assert {citation["fact_id"] for citation in answer["source_citations"]} == {
        str(fact.id) for fact in facts
    }


@pytest.mark.asyncio
async def test_fee_schedule_conflicting_with_verified_fact_returns_conflict():
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    fee = AcademicFee(
        id=uuid.uuid4(),
        college_id=college_id,
        course_id=course.id,
        semester_number=1,
        fee_amount=25000,
        currency="INR",
        fee_type="SEMESTER",
        verification_status="APPROVED",
        student_category="ALL",
        component_name="Tuition",
    )
    fact = _fact(college_id, "BCA Fee", "₹28,000 per semester")
    answer = await answer_structured_question(
        _Session(college_id, courses=[course], fees=[fee], facts=[fact]),
        college_id,
        "BCA semester 1 fee",
    )

    assert answer["is_verified"] is False
    assert "disagree" in answer["message_text"].lower()
    assert any(citation.get("fact_id") == str(fact.id) for citation in answer["source_citations"])
    assert any(citation["title"] == "College fee schedule" for citation in answer["source_citations"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected_fragment"),
    [
        ("BCA ni semester fee ketli chhe?", "તફાવત"),
        ("BCA की सेमेस्टर फीस कितनी है?", "अंतर"),
    ],
)
async def test_fee_schedule_conflict_is_explained_in_question_language(query, expected_fragment):
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    fee = AcademicFee(
        id=uuid.uuid4(),
        college_id=college_id,
        course_id=course.id,
        semester_number=1,
        fee_amount=16000,
        currency="INR",
        fee_type="SEMESTER",
        verification_status="APPROVED",
        student_category="ALL",
        component_name="Tuition",
    )
    fact = _fact(college_id, "BCA Fee", "₹25,000 per semester")

    answer = await answer_structured_question(
        _Session(college_id, courses=[course], fees=[fee], facts=[fact]),
        college_id,
        query,
    )

    assert answer["is_verified"] is False
    assert expected_fragment in answer["message_text"]
    assert any(citation.get("fact_id") == str(fact.id) for citation in answer["source_citations"])


@pytest.mark.asyncio
async def test_conflicting_fee_facts_block_an_existing_fee_schedule():
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    fee = AcademicFee(
        id=uuid.uuid4(),
        college_id=college_id,
        course_id=course.id,
        semester_number=1,
        fee_amount=25000,
        currency="INR",
        fee_type="SEMESTER",
        verification_status="APPROVED",
        student_category="ALL",
        component_name="Tuition",
    )
    facts = [
        _fact(college_id, "BCA Fee", "₹25,000 per semester"),
        _fact(college_id, "BCA Fee", "₹28,000 per semester"),
    ]

    answer = await answer_structured_question(
        _Session(college_id, courses=[course], fees=[fee], facts=facts),
        college_id,
        "BCA semester 1 fee",
    )

    assert answer["is_verified"] is False
    assert "disagree" in answer["message_text"].lower()
    assert "25,000" not in answer["message_text"]
    assert "28,000" not in answer["message_text"]
    assert {
        citation["fact_id"]
        for citation in answer["source_citations"]
        if citation.get("fact_id")
    } == {
        str(fact.id) for fact in facts
    }
    assert any(citation["title"] == "College fee schedule" for citation in answer["source_citations"])


@pytest.mark.asyncio
async def test_missing_course_fee_keeps_explicit_verified_amount_unavailable_wording():
    college_id = uuid.uuid4()

    answer = await answer_structured_question(
        _Session(college_id), college_id, "Bachelor of Robotics semester 1 fee"
    )

    assert answer["is_verified"] is False
    assert "can't provide a verified amount" in answer["message_text"]
    assert "not available" in answer["message_text"]


@pytest.mark.asyncio
async def test_missing_course_fee_without_period_avoids_repeating_fee():
    college_id = uuid.uuid4()

    answer = await answer_structured_question(
        _Session(college_id), college_id, "What is the BCA fee?"
    )

    assert "amount for fee for BCA" in answer["message_text"]
    assert "fee fee" not in answer["message_text"]


@pytest.mark.asyncio
async def test_same_fee_fact_key_with_different_periods_is_not_a_conflict():
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    facts = [
        _fact(college_id, "BCA Fee", "BCA costs ₹25,000 per semester"),
        _fact(college_id, "BCA Fee", "BCA costs ₹50,000 annually"),
    ]

    answer = await answer_structured_question(
        _Session(college_id, courses=[course], facts=facts),
        college_id,
        "BCA annual fee",
    )

    assert answer["is_verified"] is True
    assert "₹50,000.00" in answer["message_text"]
    assert "₹25,000.00" not in answer["message_text"]
    assert {citation["fact_id"] for citation in answer["source_citations"]} == {
        str(fact.id) for fact in facts if "annually" in fact.fact_value
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected_amount"),
    [
        ("BCA semester fee", "₹25,000.00"),
        ("BCA annual fee", "₹50,000.00"),
    ],
)
async def test_aggregate_fee_fact_only_uses_the_matching_course_entry(query, expected_amount):
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    fact = _fact(
        college_id,
        "Tuition fees approved by FRC Gujarat",
        (
            "1. B.E. Computer Engineering: Rs. 38,000 per semester "
            "(Rs. 76,000 annually) 2. B.E. Information Technology: "
            "Rs. 38,000 per semester (Rs. 76,000 annually) "
            "8. BCA (Bachelor of Computer Applications): Rs. 25,000 per semester "
            "(Rs. 50,000 annually)"
        ),
        category="DEPARTMENTS",
    )

    answer = await answer_structured_question(
        _Session(college_id, courses=[course], facts=[fact]),
        college_id,
        query,
    )

    assert answer["is_verified"] is True
    assert expected_amount in answer["message_text"]
    assert "38,000" not in answer["message_text"]
    assert "76,000" not in answer["message_text"]
    assert answer["source_citations"][0]["fact_id"] == str(fact.id)


@pytest.mark.asyncio
async def test_aggregate_fee_fact_does_not_hide_conflicting_semester_schedules():
    college_id = uuid.uuid4()
    course = AcademicCourse(
        id=uuid.uuid4(),
        college_id=college_id,
        course_name="Bachelor of Computer Applications",
        course_abbreviation="BCA",
        course_category="UNDERGRADUATE",
        active_status=True,
        verification_status="APPROVED",
    )
    fees = [
        AcademicFee(
            id=uuid.uuid4(),
            college_id=college_id,
            course_id=course.id,
            semester_number=semester,
            fee_amount=amount,
            currency="INR",
            fee_type="SEMESTER",
            verification_status="APPROVED",
            student_category="ALL",
            component_name="Tuition",
        )
        for semester, amount in ((1, 16000), (2, 32000))
    ]
    fact = _fact(
        college_id,
        "Tuition fees approved by FRC Gujarat",
        (
            "1. B.E. Computer Engineering: Rs. 38,000 per semester "
            "(Rs. 76,000 annually) 8. BCA (Bachelor of Computer Applications): "
            "Rs. 25,000 per semester (Rs. 50,000 annually)"
        ),
        category="DEPARTMENTS",
    )

    answer = await answer_structured_question(
        _Session(college_id, courses=[course], fees=fees, facts=[fact]),
        college_id,
        "BCA semester fee",
    )

    assert answer["is_verified"] is False
    assert "disagree" in answer["message_text"].lower()
    assert not any(amount in answer["message_text"] for amount in ("16,000", "25,000", "32,000"))
    assert any(citation.get("fact_id") == str(fact.id) for citation in answer["source_citations"])
    assert sum(citation["title"] == "College fee schedule" for citation in answer["source_citations"]) == 2


@pytest.mark.asyncio
async def test_unapproved_or_other_tenant_facts_are_never_retrieved():
    ait_id, rcti_id = uuid.uuid4(), uuid.uuid4()
    facts = [
        _fact(ait_id, "BCA Fee", "₹25,000 per semester", status="PENDING"),
        _fact(rcti_id, "BCA Fee", "₹99,000 per semester"),
    ]
    session = _Session(ait_id, facts=facts)
    result = await retrieve_approved_facts(session, ait_id, "BCA semester fee")

    assert result.matches == []
    assert result.conflicts == []
    query_params = session.statements[0].compile().params
    assert ait_id in query_params.values()
    assert "ADMIN_VERIFIED" in query_params.values()


@pytest.mark.asyncio
async def test_pdf_fact_citation_uses_real_document_name_and_page():
    college_id, document_id = uuid.uuid4(), uuid.uuid4()
    fact = ExtractedFact(
        id=uuid.uuid4(),
        college_id=college_id,
        source_type="PDF",
        source_id=document_id,
        category="ADMISSIONS",
        fact_key="Page 7 paragraph 2",
        fact_value="Admission applications are submitted online.",
        verification_status="ADMIN_VERIFIED",
    )
    session = _Session(
        college_id,
        facts=[fact],
        documents=[(document_id, "Approved Admission Guide.pdf", "Approved Admission Guide", "COMPLETED")],
    )
    result = await retrieve_approved_facts(session, college_id, "admission process")

    assert result.matches[0].citation()["title"] == "Approved Admission Guide.pdf"
    assert result.matches[0].citation()["page_number"] == 7
    assert result.matches[0].citation()["source_document_id"] == str(document_id)


@pytest.mark.asyncio
async def test_explicit_synthetic_structured_facts_are_not_retrieved():
    college_id = uuid.uuid4()
    facts = [
        _fact(college_id, "Hostel fee", "Synthetic audit value INR 60000"),
        _fact(college_id, "Admission process", "Submit the application online."),
    ]
    result = await retrieve_approved_facts(_Session(college_id, facts=facts), college_id, "hostel fee admission")
    assert all("Synthetic" not in match.fact.fact_value for match in result.matches)


def test_synthetic_or_ineligible_chunks_are_rejected_without_false_testimonial_match():
    ordinary = SimpleNamespace(
        chunk_text="The college publishes student testimonials each year.",
        heading="Student testimonials",
        chunk_metadata={},
    )
    synthetic = SimpleNamespace(
        chunk_text="Official hostel fees are INR 60000.",
        heading="Fees",
        chunk_metadata={"original_filename": "AIT_Production_E2E_Audit.pdf"},
    )
    explicitly_blocked = SimpleNamespace(
        chunk_text="Real admissions information.", heading="Admissions",
        chunk_metadata={"retrieval_eligible": False},
    )
    assert is_chunk_retrieval_eligible(ordinary)
    assert not is_chunk_retrieval_eligible(synthetic)
    assert not is_chunk_retrieval_eligible(explicitly_blocked)


@pytest.mark.asyncio
async def test_contact_answer_uses_only_approved_college_profile_fields():
    college_id = uuid.uuid4()
    college = SimpleNamespace(
        id=college_id,
        name="AIT",
        status="APPROVED",
        is_active=True,
        contact_phone="+91-1234567890",
        alternate_phone=None,
        contact_email="contact@example.edu",
        admission_email=None,
        admission_helpline=None,
        address_line1="College Road",
        address_line2=None,
        city="Ahmedabad",
        district=None,
        state="Gujarat",
        postal_code="380001",
        country="India",
        website_url="https://example.edu",
    )
    answer = await answer_structured_question(
        _Session(college_id, college=college),
        college_id,
        "What is the college phone number, email, address and website?",
    )

    assert answer["is_verified"] is True
    for value in ("+91-1234567890", "contact@example.edu", "College Road", "https://example.edu"):
        assert value in answer["message_text"]
    assert answer["source_citations"][0]["url"] == "https://example.edu"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    ["कॉलेज की आधिकारिक वेबसाइट क्या है?", "કોલેજની સત્તાવાર વેબસાઇટ શું છે?"],
)
async def test_localized_official_website_query_uses_approved_profile(query):
    college_id = uuid.uuid4()
    college = SimpleNamespace(
        id=college_id,
        status="APPROVED",
        is_active=True,
        contact_phone=None,
        alternate_phone=None,
        contact_email=None,
        admission_email=None,
        admission_helpline=None,
        address_line1=None,
        address_line2=None,
        city=None,
        district=None,
        state=None,
        postal_code=None,
        country=None,
        website_url="https://example.edu",
    )

    answer = await answer_structured_question(
        _Session(college_id, college=college), college_id, query
    )

    assert answer["is_verified"] is True
    assert "https://example.edu" in answer["message_text"]


@pytest.mark.asyncio
async def test_admission_and_facility_questions_do_not_query_the_photo_gallery():
    college_id = uuid.uuid4()
    admission_session = _Session(college_id)
    facility_session = _Session(college_id)

    assert await answer_structured_question(
        admission_session, college_id, "What is the admission process?"
    ) is None
    assert await answer_structured_question(
        facility_session, college_id, "What facilities are available in the library?"
    ) is None
    assert admission_session.statements == []
    assert facility_session.statements == []


@pytest.mark.asyncio
async def test_only_explicit_photo_request_enters_gallery_lookup():
    college_id = uuid.uuid4()
    session = _Session(college_id)
    answer = await answer_structured_question(
        session, college_id, "Show me photos of the library"
    )

    assert answer["is_verified"] is False
    assert "photographs" in answer["message_text"].lower()
    assert any(
        statement.column_descriptions[0].get("entity") is CollegeGalleryImage
        for statement in session.statements
    )


@pytest.mark.asyncio
async def test_rag_includes_approved_facts_as_cited_context_for_institutional_questions():
    college_id = uuid.uuid4()
    fact = _fact(college_id, "Scholarships", "Approved MYSY scholarship applies to eligible students.", category="SCHOLARSHIP")
    session = _Session(college_id, facts=[fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
        patch.object(rag, "_generate_follow_up_suggestions", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock(return_value={
            "text": "MYSY applies to eligible students.",
            "provider": "GEMINI",
            "model": "test-model",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        })
        answer = await rag.answer_question(
            college_id=college_id,
            query="Is MYSY scholarship available?",
            session=session,
        )

    context = provider.generate_response.call_args.kwargs["context_chunks"]
    assert any("MYSY scholarship" in item["text"] for item in context)
    assert answer["is_verified"] is True
    assert answer["source_citations"][0]["fact_id"] == str(fact.id)


@pytest.mark.asyncio
async def test_romanized_gujarati_admission_question_uses_approved_fact_context():
    college_id = uuid.uuid4()
    fact = _fact(
        college_id,
        "Admission Process",
        "Students apply through the official admissions portal.",
        category="ADMISSIONS",
    )
    session = _Session(college_id, facts=[fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
        patch.object(rag, "_generate_follow_up_suggestions", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock(return_value={
            "text": "પ્રવેશ માટે સત્તાવાર પોર્ટલનો ઉપયોગ કરો.",
            "provider": "GEMINI",
            "model": "test-model",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        })
        answer = await rag.answer_question(
            college_id=college_id,
            query="AIT ni admission process shu chhe?",
            session=session,
        )

    call = provider.generate_response.call_args.kwargs
    assert call["language"] == "gu"
    assert any("official admissions portal" in item["text"] for item in call["context_chunks"])
    assert answer["source_citations"][0]["fact_id"] == str(fact.id)


@pytest.mark.asyncio
async def test_unapproved_institutional_fact_returns_unavailable_without_general_ai():
    college_id = uuid.uuid4()
    pending = _fact(college_id, "Hostel", "AIT has a hostel.", status="PENDING", category="FACILITIES")
    session = _Session(college_id, facts=[pending])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock()
        answer = await rag.answer_question(
            college_id=college_id,
            query="Does AIT have hostel facilities?",
            session=session,
            language="en",
        )

    provider.generate_response.assert_not_awaited()
    assert answer["is_verified"] is False
    assert answer["answer_source_type"] == "NO_RELIABLE_INFORMATION"
    assert answer["source_citations"] == []


@pytest.mark.asyncio
async def test_facilities_question_does_not_use_fee_or_deposit_facts_as_evidence():
    college_id = uuid.uuid4()
    fee_fact = _fact(
        college_id,
        "Library and Laboratory Security Deposit",
        "Rs. 3,000 one-time",
        category="FEES",
    )
    session = _Session(college_id, facts=[fee_fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock()
        answer = await rag.answer_question(
            college_id=college_id,
            query="What facilities are available in the library?",
            session=session,
            language="en",
        )

    provider.generate_response.assert_not_awaited()
    assert answer["is_verified"] is False
    assert answer["answer_source_type"] == "NO_RELIABLE_INFORMATION"
    assert answer["source_citations"] == []


@pytest.mark.asyncio
async def test_hostel_question_does_not_use_unrelated_library_fact_as_evidence():
    college_id = uuid.uuid4()
    library_fact = _fact(
        college_id,
        "Library Facilities",
        "The library has group study rooms.",
        category="FACILITIES",
    )
    session = _Session(college_id, facts=[library_fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock(return_value={
            "text": "The library has group study rooms.",
            "provider": "GEMINI",
            "model": "test-model",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        })
        answer = await rag.answer_question(
            college_id=college_id,
            query="Does AIT have hostel facilities?",
            session=session,
            language="en",
        )

    provider.generate_response.assert_not_awaited()
    assert answer["is_verified"] is False
    assert answer["answer_source_type"] == "NO_RELIABLE_INFORMATION"
    assert answer["source_citations"] == []


@pytest.mark.asyncio
async def test_hostel_question_uses_matching_approved_hostel_fact():
    college_id = uuid.uuid4()
    hostel_fact = _fact(
        college_id,
        "Hostel Facilities",
        "The college provides student hostel accommodation.",
        category="FACILITIES",
    )
    session = _Session(college_id, facts=[hostel_fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch.object(rag, "get_recent_conversation_context", new=AsyncMock(return_value=[])),
        patch.object(rag, "_generate_follow_up_suggestions", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock(return_value={
            "text": "The college provides student hostel accommodation.",
            "provider": "GEMINI",
            "model": "test-model",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        })
        answer = await rag.answer_question(
            college_id=college_id,
            query="Does AIT have hostel facilities?",
            session=session,
            language="en",
        )

    context = provider.generate_response.call_args.kwargs["context_chunks"]
    assert any("student hostel accommodation" in item["text"] for item in context)
    assert answer["is_verified"] is True
    assert answer["source_citations"][0]["fact_id"] == str(hostel_fact.id)


@pytest.mark.asyncio
async def test_another_tenant_fact_is_not_answered_for_the_current_college():
    ait_id, rcti_id = uuid.uuid4(), uuid.uuid4()
    ait_fact = _fact(ait_id, "Hostel", "AIT has a hostel.", category="FACILITIES")
    session = _Session(rcti_id, facts=[ait_fact])
    rag = RAGService()

    with (
        patch.object(rag, "_retrieve_candidate_chunks", new=AsyncMock(return_value=[])),
        patch("app.services.rag_service.find_managed_injection_match", new=AsyncMock(return_value=None)),
        patch("app.services.rag_service.ai_provider_service") as provider,
    ):
        provider.generate_response = AsyncMock()
        answer = await rag.answer_question(
            college_id=rcti_id,
            query="Does AIT have hostel facilities?",
            session=session,
            language="en",
        )

    provider.generate_response.assert_not_awaited()
    assert answer["source_citations"] == []
    assert "AIT has a hostel" not in answer["answer_text"]
