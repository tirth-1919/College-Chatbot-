"""Exact academic and approved-gallery lookup scoped to an active college."""
import re
import uuid
from datetime import date
from decimal import Decimal
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicCourse, AcademicFee, CollegeGalleryImage
from app.models.college import College
from app.services.multilingual_config import multilingual_config
from app.services.question_intent_service import classify_question, tokenize
from app.services.structured_fact_service import (
    FactMatch,
    FactRetrieval,
    retrieve_approved_facts,
)


def _norm(text: str | None) -> str:
    return re.sub(r"[^\w]+", " ", (text or "").casefold(), flags=re.UNICODE).strip()


def _normalise_course_query(text: str) -> str:
    """Normalize common course-list spelling variants before intent matching."""
    text = _norm(text)
    aliases = {"cource": "course", "cources": "courses", "corse": "course", "corses": "courses"}
    return " ".join(aliases.get(token, token) for token in text.split())


def _is_course_listing_question(text: str) -> bool:
    tokens = set(text.split())
    if tokens & {"admission", "admissions", "प्रवेश", "દાખલ", "પ્રવેશ"}:
        return False
    asks_about_programs = bool(tokens & {"course", "courses", "program", "programs", "branch", "branches", "degree", "degrees", "diploma"})
    asks_for_list = bool(tokens & {"which", "list", "all", "offer", "offers", "offered", "provide", "provides", "provided", "available", "show"})
    asks_for_list = asks_for_list or bool({"what", "courses"} <= tokens)
    return asks_about_programs and asks_for_list


def _requested_semester(text: str):
    s = _norm(text)
    words = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8}
    # Parse the explicit "semester N" form first. Only accept the supported
    # range so a numeric course code or generated suffix before "semester"
    # cannot be mistaken for the requested semester.
    m = re.search(r"\b(?:semester|sem)\s*(1[0-6]|[1-9])\b", s)
    if m:
        return int(m.group(1))
    m = re.search(r"(?<!\d)(1[0-6]|[1-9])(?:st|nd|rd|th)?\s+semester\b", s)
    if m:
        return int(m.group(1))
    for word, number in words.items():
        if word in s and ("semester" in s or "sem" in s):
            return number
    return None


def _requested_academic_year(text: str):
    match = re.search(r"\b(20\d{2}\s*[-/]\s*(?:20)?\d{2})\b", text)
    return re.sub(r"\s+", "", match.group(1)).replace("/", "-") if match else None


_FEE_AMOUNT_RE = re.compile(
    r"(?P<currency>₹|INR\b|Rs\.?)?\s*(?P<amount>\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_SEMESTER_FEE_WORDS = ("semester", "per sem", "semesterly", "સેમેસ્ટર", "सेमेस्टर")
_ANNUAL_FEE_WORDS = (
    "annual", "annually", "yearly", "per year", "per annum", "વાર્ષિક", "સાલ",
    "वार्षिक", "सालाना",
)
_FEE_LIST_ITEM_RE = re.compile(r"(?<!\S)(?:\d+[.)]|[-*•])\s+")


def _fee_fact_value_for_course(
    match: FactMatch,
    course: AcademicCourse | None,
) -> str | None:
    value = match.fact.fact_value
    if course is None:
        return value

    aliases = tuple(
        _norm(alias)
        for alias in (course.course_abbreviation, course.course_code, course.course_name)
        if alias
    )
    segments = _FEE_LIST_ITEM_RE.split(value)
    if len(segments) > 1:
        matching_segments = [
            segment.strip()
            for segment in segments
            if any(alias in _norm(segment) for alias in aliases)
        ]
        return " ".join(matching_segments) or None

    key_text = _norm(match.fact.fact_key)
    value_text = _norm(value)
    if any(alias in key_text or alias in value_text for alias in aliases):
        return value
    return None


def _fee_fact_amounts(
    match: FactMatch,
    course: AcademicCourse | None = None,
) -> list[tuple[str, Decimal, str]]:
    """Extract typed amounts only when the approved fact labels their period."""
    value = _fee_fact_value_for_course(match, course)
    if value is None:
        return []
    amounts: list[tuple[str, Decimal, str]] = []
    for amount_match in _FEE_AMOUNT_RE.finditer(value):
        start, end = amount_match.span()
        if re.search(r"\s*[-/]\s*(?:19|20)?\d{2}", value[end:end + 8]) or re.search(
            r"(?:19|20)\d{2}\s*[-/]\s*$", value[max(0, start - 8):start]
        ):
            continue
        nearby_periods = []
        for period, terms in (
            ("SEMESTER", _SEMESTER_FEE_WORDS),
            ("ANNUAL", _ANNUAL_FEE_WORDS),
        ):
            for term in terms:
                for term_match in re.finditer(re.escape(term), value, re.IGNORECASE):
                    if term_match.end() <= start:
                        distance = start - term_match.end()
                    elif term_match.start() >= end:
                        distance = term_match.start() - end
                    else:
                        distance = 0
                    if distance <= 35:
                        nearby_periods.append((distance, period))
        if not nearby_periods:
            continue
        nearest_distance = min(distance for distance, _ in nearby_periods)
        nearest_periods = {
            period for distance, period in nearby_periods if distance == nearest_distance
        }
        if len(nearest_periods) != 1:
            continue
        period = next(iter(nearest_periods))
        amount = Decimal(amount_match.group("amount").replace(",", ""))
        raw_currency = amount_match.group("currency") or ""
        currency = "INR" if raw_currency else ""
        amounts.append((period, amount, currency))
    return amounts


def _fee_fact_citations(
    matches: list[FactMatch],
    period: str | None = None,
    course: AcademicCourse | None = None,
) -> list[dict]:
    selected = [
        match for match in matches
        if period is None or any(item[0] == period for item in _fee_fact_amounts(match, course))
    ]
    return [match.citation() for match in selected]


def _fee_fact_scope(match: FactMatch) -> tuple[str | None, str | None]:
    scope_text = f"{match.fact.fact_key} {match.fact.fact_value}"
    scope_tokens = tokenize(scope_text)
    category = next((name for token, name in (
        ("boys", "BOYS"), ("boy", "BOYS"), ("tfw", "TFW"),
        ("girls", "GIRLS"), ("girl", "GIRLS"),
    ) if token in scope_tokens), None)
    year_match = re.search(r"\b(20\d{2}\s*[-/]\s*(?:20)?\d{2})\b", scope_text)
    year = re.sub(r"\s+", "", year_match.group(1)).replace("/", "-") if year_match else None
    return category, year


def _fee_fact_matches_schedule(
    match: FactMatch,
    category: str | None,
    academic_year: str | None,
) -> bool:
    fact_category, fact_year = _fee_fact_scope(match)
    category_matches = fact_category in (None, category) if category else fact_category is None
    year_matches = fact_year in (None, academic_year) if academic_year else fact_year is None
    return category_matches and year_matches


def _is_fee_fact(match: FactMatch) -> bool:
    tokens = tokenize(
        f"{match.fact.category} {match.fact.fact_key} {match.fact.fact_value}"
    )
    return bool(tokens & {
        "fee", "fees", "tuition", "cost", "charges", "semester", "annual",
        "yearly", "ફી", "ફીસ", "शुल्क", "फीस", "वार्षिक",
    }) or "₹" in match.fact.fact_value or "INR" in match.fact.fact_value.upper()


def _fee_fact_matches_course(match: FactMatch, course: AcademicCourse | None) -> bool:
    return _fee_fact_value_for_course(match, course) is not None


def _fee_schedule_disagreement_message(course_name: str, language: str) -> str:
    messages = {
        "hi": f"{course_name} की स्वीकृत फीस जानकारी में अंतर है। लागू राशि के लिए कृपया कॉलेज से पुष्टि करें।",
        "gu": f"{course_name} માટેની મંજૂર ફી માહિતીમાં તફાવત છે. લાગુ પડતી રકમ માટે કૃપા કરીને કોલેજ પાસેથી પુષ્ટિ કરો.",
        "hinglish": f"{course_name} ki approved fee information mein antar hai. Applicable amount ke liye college se confirm karein.",
    }
    return messages.get(
        language,
        f"Approved fee records for {course_name} disagree. Please ask the college to verify the applicable amount.",
    )


def _fee_fact_response(
    matches: list[FactMatch],
    course_name: str,
    requested_type: str | None,
    requested_category: str | None = None,
    requested_year: str | None = None,
    language: str = "en",
    course: AcademicCourse | None = None,
) -> dict | None:
    parsed = []
    for match in matches:
        category, year = _fee_fact_scope(match)
        if requested_category and category != requested_category:
            continue
        if requested_year and year != requested_year:
            continue
        for period, amount, currency in _fee_fact_amounts(match, course):
            if requested_type is None or period == requested_type:
                parsed.append((match, period, amount, currency, category, year))
    if not parsed:
        return None

    by_period_scope: dict[tuple[str, str | None, str | None], set[tuple[Decimal, str]]] = {}
    period_citations: dict[tuple[str, str | None, str | None], list[FactMatch]] = {}
    for match, period, amount, currency, category, year in parsed:
        scope = (period, category, year)
        by_period_scope.setdefault(scope, set()).add((amount, currency))
        period_citations.setdefault(scope, []).append(match)
    if any(len(amounts) > 1 for amounts in by_period_scope.values()):
        conflicting_matches = [
            match for scope, matches_for_period in period_citations.items()
            if len(by_period_scope[scope]) > 1
            for match in matches_for_period
        ]
        disagree_messages = {
            "hi": f"{course_name} की स्वीकृत फीस संबंधी जानकारी में अंतर है। कृपया लागू राशि के लिए कॉलेज से पुष्टि करें।",
            "gu": f"{course_name} માટેની મંજૂર ફી માહિતીમાં તફાવત છે. લાગુ પડતી રકમ માટે કૃપા કરીને કોલેજ પાસેથી પુષ્ટિ કરો.",
            "hinglish": f"{course_name} ki approved fee information alag hai. Applicable amount ke liye college se confirm karein.",
        }
        return {
            "message_text": disagree_messages.get(
                language,
                f"Approved fee records for {course_name} disagree. Please ask the college to verify the applicable amount before relying on a fee figure.",
            ),
            "answer_source_type": "NO_RELIABLE_INFORMATION",
            "is_verified": False,
            "source_citations": list({match.fact.id: match.citation() for match in conflicting_matches}.values()),
        }

    labels = {
        "en": {"SEMESTER": "Per semester", "ANNUAL": "Annual"},
        "hi": {"SEMESTER": "प्रति सेमेस्टर", "ANNUAL": "वार्षिक"},
        "gu": {"SEMESTER": "પ્રતિ સેમેસ્ટર", "ANNUAL": "વાર્ષિક"},
        "hinglish": {"SEMESTER": "Per semester", "ANNUAL": "Annual"},
    }.get(language, {"SEMESTER": "Per semester", "ANNUAL": "Annual"})
    titles = {
        "hi": f"{course_name} के लिए सत्यापित फीस",
        "gu": f"{course_name} માટે ચકાસાયેલ ફી",
        "hinglish": f"{course_name} ke liye verified fees",
    }
    lines = []
    citations: dict[uuid.UUID, dict] = {}
    for period in ("SEMESTER", "ANNUAL"):
        period_scopes = [scope for scope in by_period_scope if scope[0] == period]
        if not period_scopes:
            continue
        for scope in period_scopes:
            amount, currency = next(iter(by_period_scope[scope]))
            formatted = f"₹{amount:,.2f}" if currency == "INR" else f"{amount:,.2f}"
            qualifiers = []
            if scope[1]:
                qualifiers.append(scope[1].title())
            if scope[2]:
                qualifiers.append(f"Academic year {scope[2]}")
            qualifier_text = f" ({', '.join(qualifiers)})" if qualifiers else ""
            lines.append(f"- {labels[period]}{qualifier_text}: {formatted}")
            for match in period_citations[scope]:
                citations[match.fact.id] = match.citation()
    return {
        "message_text": f"**{titles.get(language, f'Verified fees for {course_name}')}**\n\n" + "\n".join(lines),
        "answer_source_type": "ADMIN_VERIFIED",
        "is_verified": True,
        "source_citations": list(citations.values()),
    }


def _contact_answer(college: College, query: str) -> dict:
    tokens = tokenize(query)
    asks_admissions = bool(tokens & {"admission", "admissions", "પ્રવેશ", "एडमिशन"})
    records: list[tuple[str, str | None]] = []
    if tokens & {"phone", "telephone", "mobile", "number", "फोन", "मोबाइल", "ફોન", "મોબાઇલ", "helpline"}:
        if asks_admissions and college.admission_helpline:
            records.append(("Admissions helpline", college.admission_helpline))
        elif college.contact_phone:
            records.append(("College phone", college.contact_phone))
        if not records and college.alternate_phone:
            records.append(("Alternate phone", college.alternate_phone))
    if tokens & {"email", "e-mail", "ईमेल", "ઈમેલ"}:
        email = college.admission_email if asks_admissions and college.admission_email else college.contact_email
        if email:
            records.append(("Email", email))
    if tokens & {"address", "पता", "સરનામું"}:
        address = ", ".join(
            value for value in (
                college.address_line1, college.address_line2, college.city,
                college.district, college.state, college.postal_code, college.country,
            ) if value
        )
        if address:
            records.append(("Address", address))
    if tokens & {"website", "web", "url", "वेबसाइट", "વેબસાઇટ"} and college.website_url:
        records.append(("Official website", college.website_url))

    if not records:
        return {
            "message_text": "The requested contact information is not available in the approved college profile.",
            "answer_source_type": "NO_RELIABLE_INFORMATION",
            "is_verified": False,
            "source_citations": [],
        }
    citation = {
        "title": "Approved college profile",
        "source_name": "Approved college profile",
        "source_type": "ADMIN_VERIFIED",
        "source_record_id": str(college.id),
    }
    if college.website_url:
        citation["url"] = college.website_url
    return {
        "message_text": "**College contact information**\n\n" + "\n".join(
            f"- {label}: {value}" for label, value in records
        ),
        "answer_source_type": "ADMIN_VERIFIED",
        "is_verified": True,
        "source_citations": [citation],
    }


def _course_matches(text: str, courses):
    query = _norm(text)
    matches = {}
    for course in courses:
        names = [course.course_name, course.course_code or "", course.course_abbreviation or "", course.branch_name or ""]
        lengths = [len(norm) for alias in names if (norm := _norm(alias)) and (norm in query or query in norm)]
        if lengths:
            matches[course.id] = (max(lengths), course)
    if not matches:
        return []
    best_length = max(length for length, _ in matches.values())
    return [course for length, course in matches.values() if length == best_length]


def _course_match(text: str, courses):
    matches = _course_matches(text, courses)
    return matches[0] if len(matches) == 1 else None


def _course_citation(course: AcademicCourse):
    return {"title": course.course_name, "source_type": "ADMIN_VERIFIED",
            **({"page_number": course.source_page} if course.source_page else {}),
            **({"source_document_id": str(course.source_document)} if course.source_document else {})}


async def answer_structured_question(db: AsyncSession, college_id: uuid.UUID, prompt: str, context_query: str = ""):
    """Return a grounded response, or None when the prompt is outside this layer."""
    q = _normalise_course_query(prompt)
    context_norm = _normalise_course_query(context_query)
    intent = classify_question(prompt)
    language = multilingual_config.auto_detect_and_normalize(prompt, "en")
    fee_intent = intent == "fee"
    course_terms = {"course", "courses", "program", "programs", "branch", "branches", "engineering", "diploma", "bca", "mca", "btech", "mtech", "bachelor", "master", "science", "pharmacy", "architecture", "design", "vocational", "computer", "civil", "mechanical", "electrical", "data", "cyber", "ai"}
    q_tokens = tokenize(prompt) | tokenize(context_query)
    has_course_hint = bool(q_tokens & course_terms)
    image_intent = intent == "image"
    course_listing_intent = intent == "course_list" or _is_course_listing_question(q)
    if not has_course_hint and not image_intent and intent not in {"contact", "course_list"}:
        return None
    if intent == "contact":
        college = (await db.execute(select(College).where(
            College.id == college_id,
            College.status == "APPROVED",
            College.is_active.is_(True),
        ))).scalar_one_or_none()
        if college:
            return _contact_answer(college, prompt)
        return {
            "message_text": "The requested contact information is not available in the approved college profile.",
            "answer_source_type": "NO_RELIABLE_INFORMATION",
            "is_verified": False,
            "source_citations": [],
        }

    courses = []
    if has_course_hint or fee_intent or course_listing_intent:
        courses = (await db.execute(select(AcademicCourse).where(
            AcademicCourse.college_id == college_id,
            AcademicCourse.active_status.is_(True),
            AcademicCourse.verification_status.in_(["APPROVED", "VERIFIED"]),
        ))).scalars().all()
    semester = _requested_semester(prompt)
    requested_year = _requested_academic_year(prompt)
    q_tokens = tokenize(prompt)
    requested_category = next((category for terms, category in (
        ({"boys", "boy"}, "BOYS"), ({"tfw"}, "TFW"), ({"girls", "girl"}, "GIRLS"),
    ) if q_tokens & terms), None)
    matching_courses = _course_matches(q + " " + context_norm, courses)
    course = matching_courses[0] if len(matching_courses) == 1 else None
    if fee_intent:
        if len(matching_courses) > 1:
            options = ", ".join(item.course_name for item in matching_courses)
            return {"message_text": f"I found more than one matching course ({options}). Please specify the full course name; I won't guess a fee amount.",
                    "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}

        fee_type = "SEMESTER" if semester else "ANNUAL" if "per year" in q else next((kind for terms, kind in (
            ({"annual", "yearly", "वार्षिक", "सालाना", "વાર્ષિક"}, "ANNUAL"),
            ({"semester", "sem", "सेमेस्टर", "સેમેસ્ટર"}, "SEMESTER"),
            ({"tuition"}, "TUITION"), ({"admission"}, "ADMISSION"),
            ({"registration"}, "REGISTRATION"), ({"examination"}, "EXAMINATION"),
            ({"total"}, "TOTAL"),
        ) if q_tokens & terms), None)

        course_label = course.course_name if course else next(
            (term.upper() for term in ("bca", "mca", "btech", "mtech", "diploma") if term in q_tokens),
            "the requested course",
        )

        fees = []
        if course and fee_type:
            stmt = select(AcademicFee).where(
                AcademicFee.college_id == college_id,
                AcademicFee.course_id == course.id,
                AcademicFee.fee_type == fee_type,
                AcademicFee.verification_status.in_(["APPROVED", "VERIFIED"]),
                or_(AcademicFee.effective_from.is_(None), AcademicFee.effective_from <= date.today()),
                or_(AcademicFee.effective_until.is_(None), AcademicFee.effective_until >= date.today()),
            )
            if fee_type == "ANNUAL" or fee_type != "SEMESTER":
                stmt = stmt.where(AcademicFee.semester_number.is_(None))
            elif semester:
                stmt = stmt.where(AcademicFee.semester_number == semester)
            if requested_category:
                stmt = stmt.where(AcademicFee.student_category.in_([requested_category, "ALL"]))
            if requested_year:
                stmt = stmt.where(AcademicFee.academic_year == requested_year)
            stmt = stmt.order_by(
                AcademicFee.academic_year.desc().nullslast(),
                AcademicFee.effective_from.desc().nullslast(),
                AcademicFee.semester_number,
            )
            fees = (await db.execute(stmt)).scalars().all()
        retrieved_facts = await retrieve_approved_facts(db, college_id, prompt)
        fact_retrieval = FactRetrieval(
            matches=[
                match
                for match in (
                    retrieved_facts.matches
                    + [match for group in retrieved_facts.conflicts for match in group]
                )
                if _is_fee_fact(match) and _fee_fact_matches_course(match, course)
            ],
            conflicts=[],
        )

        if fees and not requested_category:
            categories = {fee.student_category for fee in fees if fee.student_category not in (None, "ALL")}
            if categories:
                return {"message_text": f"Which student category do you mean for {course_label} (Boys, TFW, or Girls)? I won't assume a fee category.",
                        "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        if fees:
            if fee_type is None:
                raise RuntimeError("A fee schedule was selected without a requested fee type.")
            chosen_year = requested_year or next((fee.academic_year for fee in fees if fee.academic_year), None)
            if chosen_year:
                fees = [fee for fee in fees if fee.academic_year == chosen_year]

            fee_groups: dict[tuple[int | None, str, str, str], list[AcademicFee]] = {}
            for fee in fees:
                key = (fee.semester_number, fee.component_name or fee.fee_type, fee.student_category or "ALL", fee.currency)
                fee_groups.setdefault(key, []).append(fee)
            if any(len({Decimal(item.fee_amount) for item in rows}) > 1 for rows in fee_groups.values()):
                citations = [{"title": "College fee schedule", "source_type": "ADMIN_VERIFIED",
                              **({"page_number": item.source_page} if item.source_page else {}),
                              **({"source_document_id": str(item.source_document)} if item.source_document else {})}
                             for item in fees]
                return {"message_text": _fee_schedule_disagreement_message(course_label, language),
                        "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": citations}

            schedule_totals: dict[str, set[Decimal]] = {}
            if fee_type == "SEMESTER":
                totals_by_semester: dict[int | None, Decimal] = {}
                for fee in fees:
                    totals_by_semester[fee.semester_number] = totals_by_semester.get(fee.semester_number, Decimal("0")) + Decimal(fee.fee_amount)
                schedule_totals["SEMESTER"] = set(totals_by_semester.values())
            else:
                schedule_totals[fee_type] = {sum((Decimal(fee.fee_amount) for fee in fees), Decimal("0"))}
            fact_amounts = {
                period: {amount for item in fact_retrieval.matches
                         if _fee_fact_matches_schedule(item, requested_category, requested_year)
                         for fact_period, amount, _ in _fee_fact_amounts(item, course)
                         if fact_period == period}
                for period in schedule_totals
            }
            if any(
                amounts and amounts != schedule_totals[period]
                for period, amounts in fact_amounts.items()
            ):
                citations = [{"title": "College fee schedule", "source_type": "ADMIN_VERIFIED",
                              **({"page_number": item.source_page} if item.source_page else {}),
                              **({"source_document_id": str(item.source_document)} if item.source_document else {})}
                             for item in fees]
                citations.extend(
                    _fee_fact_citations(
                        [item for item in fact_retrieval.matches
                         if _fee_fact_matches_schedule(item, requested_category, requested_year)],
                        fee_type,
                        course,
                    )
                )
                return {"message_text": _fee_schedule_disagreement_message(course_label, language),
                        "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False,
                        "source_citations": citations}

            college_name = await db.scalar(select(College.name).where(College.id == college_id))
            heading = f"{college_name} – " if college_name else ""
            period_labels = {
                "en": (f"Semester {semester}" if semester else fee_type.title(), "Fee type", "Verification"),
                "hi": (f"सेमेस्टर {semester}" if semester else "वार्षिक" if fee_type == "ANNUAL" else fee_type.title(), "फीस प्रकार", "सत्यापन"),
                "gu": (f"સેમેસ્ટર {semester}" if semester else "વાર્ષિક" if fee_type == "ANNUAL" else fee_type.title(), "ફીનો પ્રકાર", "ચકાસણી"),
                "hinglish": (f"Semester {semester}" if semester else fee_type.title(), "Fee type", "Verification"),
            }
            detail, fee_type_label, verification_label = period_labels.get(language, period_labels["en"])
            category_label = f" · Category: {requested_category.title()}" if requested_category else ""
            year = f" · Academic year {chosen_year}" if chosen_year else ""
            format_amount = lambda amount, currency: f"{currency} {amount:,.2f}" if currency != "INR" else f"₹{amount:,.2f}"
            lines = []
            seen_fee_lines = set()
            for fee in fees:
                label = fee.component_name or fee.fee_type.title()
                if fee_type == "SEMESTER" and not semester and fee.semester_number:
                    label = f"Semester {fee.semester_number} · {label}"
                if requested_category and fee.student_category not in (None, "ALL"):
                    label = f"{label} ({fee.student_category.title()})"
                line = f"- {label}: {format_amount(fee.fee_amount, fee.currency)}"
                if line not in seen_fee_lines:
                    lines.append(line)
                    seen_fee_lines.add(line)
            fee_suffix = {"hi": "शुल्क", "gu": "ફી"}.get(language, "Fee")
            text = f"**{heading}{course_label} {detail} {fee_suffix}**{category_label}{year}\n\n" + "\n".join(lines) + f"\n\n{fee_type_label}: {fees[0].fee_type.title()} · {verification_label}: {fees[0].verification_status.title()}"
            citations = [{"title": "College fee schedule", "source_type": "ADMIN_VERIFIED",
                          **({"page_number": fee.source_page} if fee.source_page else {}),
                          **({"source_document_id": str(fee.source_document)} if fee.source_document else {})}
                         for fee in fees]
            citations.extend(
                _fee_fact_citations(
                    [item for item in fact_retrieval.matches
                     if _fee_fact_matches_schedule(item, requested_category, requested_year)],
                    fee_type,
                    course,
                )
            )
            return {"message_text": text, "answer_source_type": "ADMIN_VERIFIED", "is_verified": True,
                    "source_citations": citations}

        fact_answer = _fee_fact_response(
            fact_retrieval.matches, course_label, fee_type,
            requested_category, requested_year, language, course,
        )
        if fact_answer:
            return fact_answer
        if fee_type is None and course:
            return {"message_text": f"Which semester or fee type do you mean for {course.course_name}? I can only provide amounts listed in this college's verified fee catalogue.",
                    "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        requested = f"Semester {semester}" if semester else fee_type.title() if fee_type else None
        no_fee_messages = {
            "hi": (
                f"कॉलेज के स्वीकृत रिकॉर्ड में {course_label} के लिए सत्यापित {requested} फीस उपलब्ध नहीं है।"
                if requested else f"कॉलेज के स्वीकृत रिकॉर्ड में {course_label} के लिए सत्यापित फीस उपलब्ध नहीं है।"
            ),
            "gu": (
                f"કોલેજના મંજૂર રેકોર્ડમાં {course_label} માટે ચકાસાયેલ {requested} ફી ઉપલબ્ધ નથી."
                if requested else f"કોલેજના મંજૂર રેકોર્ડમાં {course_label} માટે ચકાસાયેલ ફી ઉપલબ્ધ નથી."
            ),
            "hinglish": (
                f"College ke approved records mein {course_label} ke liye verified {requested} fee available nahi hai."
                if requested else f"College ke approved records mein {course_label} ke liye verified fee available nahi hai."
            ),
        }
        requested_fee = f"{requested} fee" if requested else "fee"
        default_no_fee_message = (
            f"I can't provide a verified amount for {requested_fee} for {course_label}; it is not available in this college's approved records."
            if course is None
            else f"I don't have a verified {requested_fee} for {course_label} in this college's approved records."
        )
        return {"message_text": no_fee_messages.get(
                    language,
                    default_no_fee_message,
                ),
                "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}

    if course:
        requested_field = next((field for term, field in (("eligibility", "eligibility"), ("duration", "duration"), ("syllabus", "syllabus_information")) if term in q), None)
        if requested_field:
            value = getattr(course, requested_field)
            if not value:
                return {"message_text": f"No verified {requested_field.replace('_', ' ')} information is registered for {course.course_name} at this college.", "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
            return {"message_text": f"**{course.course_name} · {requested_field.replace('_', ' ').title()}**\n\n{value}", "answer_source_type": "ADMIN_VERIFIED", "is_verified": True, "source_citations": [_course_citation(course)]}

    if course_listing_intent or ("does this college" in q and any(x in q for x in ("course", "program", "branch", "degree", "diploma"))):
        if not courses:
            return {"message_text": "No approved courses are currently listed for this college.", "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        lines = [f"• {c.course_name}" + (f" ({c.course_abbreviation})" if c.course_abbreviation else "") for c in courses]
        return {"message_text": "**Approved courses available at this college**\n\n" + "\n".join(lines),
                "answer_source_type": "ADMIN_VERIFIED", "is_verified": True,
                "source_citations": [_course_citation(course) for course in courses]}

    if image_intent:
        category_aliases = (
            ({"admission", "admissions", "admin"}, "ADMISSIONS"),
            ({"library", "libraries"}, "LIBRARY"),
            ({"laboratory", "laboratories", "lab", "labs"}, "LABORATORY"),
            ({"hostel", "hostels"}, "HOSTEL"),
            ({"canteen", "canteens"}, "CANTEEN"),
            ({"auditorium", "auditoriums"}, "AUDITORIUM"),
            ({"classroom", "classrooms"}, "CLASSROOM"),
            ({"entrance", "entrances"}, "ENTRANCE"),
            ({"sports", "sport"}, "SPORTS"),
            ({"event", "events", "festival", "festivals", "workshop", "workshops", "seminar", "seminars"}, "EVENTS"),
            ({"department", "departments"}, "DEPARTMENT"),
            ({"faculty", "staff"}, "FACULTY"),
            ({"campus", "building", "buildings", "facility", "facilities"}, "CAMPUS"),
        )
        query_tokens = set(q.split())
        category = next((value for aliases, value in category_aliases if query_tokens & aliases), None)
        stmt = select(CollegeGalleryImage).where(
            CollegeGalleryImage.college_id == college_id,
            CollegeGalleryImage.is_active.is_(True),
            CollegeGalleryImage.verification_status.in_(["APPROVED", "VERIFIED"]),
        )
        if category == "EVENTS":
            stmt = stmt.where(or_(
                CollegeGalleryImage.image_category.in_(("EVENTS", "TECHNICAL_FESTIVAL", "CULTURAL_FESTIVAL", "WORKSHOP", "SEMINAR")),
                CollegeGalleryImage.event_name.is_not(None),
            ))
        elif category:
            stmt = stmt.where(CollegeGalleryImage.image_category == category)
        if category == "EVENTS":
            event_terms = [part for part in q.split() if part not in {
                "show", "display", "get", "view", "see", "find", "give", "me", "the", "college", "ait", "rcti",
                "event", "events", "festival", "festivals", "workshop", "workshops", "seminar", "seminars",
                "photo", "photos", "picture", "pictures", "image", "images", "gallery", "galleries",
                "all", "latest", "what", "which", "are", "is", "organized", "at", "this", "from", "of", "for", "in", "on",
            }]
            if event_terms:
                event_query = "%" + " ".join(event_terms) + "%"
                stmt = stmt.where(or_(
                    CollegeGalleryImage.event_name.ilike(event_query),
                    CollegeGalleryImage.image_title.ilike(event_query),
                    CollegeGalleryImage.image_description.ilike(event_query),
                ))
        images = (await db.execute(stmt.order_by(CollegeGalleryImage.created_at.desc()))).scalars().all()
        if not images:
            return {"message_text": "No verified photographs matching that request are currently available for this college.",
                    "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        citations = [{"title": im.image_title, "source_type": "ADMIN_VERIFIED", "url": im.source_url,
                      "image_url": im.image_url, "image_category": im.image_category,
                      "image_description": im.image_description, "event_name": im.event_name,
                      "event_date": im.event_date.isoformat() if im.event_date else None}
                     for im in images]
        category_label = "Events" if category == "EVENTS" else "Admissions" if category == "ADMISSIONS" else category.title() if category else "College"
        return {"message_text": f"**Verified {category_label} Photographs**\n\nShowing all {len(images)} matching photograph(s) from this college.",
                "answer_source_type": "ADMIN_VERIFIED", "is_verified": True, "source_citations": citations}
    return None
