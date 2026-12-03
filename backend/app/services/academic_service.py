"""Exact academic and approved-gallery lookup scoped to an active college."""
import re
import uuid
from datetime import date
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.academic import AcademicCourse, AcademicFee, CollegeGalleryImage
from app.models.college import College


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _normalise_course_query(text: str) -> str:
    """Normalize common course-list spelling variants before intent matching."""
    text = _norm(text)
    aliases = {"cource": "course", "cources": "courses", "corse": "course", "corses": "courses"}
    return " ".join(aliases.get(token, token) for token in text.split())


def _is_course_listing_question(text: str) -> bool:
    tokens = set(text.split())
    asks_about_programs = bool(tokens & {"course", "courses", "program", "programs", "branch", "branches", "degree", "degrees", "diploma"})
    asks_for_list = bool(tokens & {"which", "what", "list", "all", "offer", "offers", "offered", "provide", "provides", "provided", "available", "show", "tell"})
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
    fee_intent = any(word in q.split() for word in ("fee", "fees", "tuition", "cost", "charges"))
    course_terms = {"course", "courses", "program", "programs", "branch", "branches", "engineering", "diploma", "bca", "mca", "btech", "mtech", "bachelor", "master", "science", "pharmacy", "architecture", "design", "vocational", "computer", "civil", "mechanical", "electrical", "data", "cyber", "ai"}
    has_course_hint = bool((set(q.split()) | set(context_norm.split())) & course_terms)
    image_intent_terms = {
        "photo", "photos", "picture", "pictures", "image", "images", "gallery", "galleries",
        "event", "events", "campus", "library", "libraries", "laboratory", "laboratories", "lab", "labs",
        "hostel", "hostels", "canteen", "canteens", "auditorium", "auditoriums", "classroom", "classrooms",
        "entrance", "entrances", "sports", "sport", "festival", "festivals", "workshop", "workshops",
        "seminar", "seminars", "admission", "admissions", "admin", "faculty", "staff", "building",
        "buildings", "facility", "facilities", "looks",
    }
    image_intent = bool(set(q.split()) & image_intent_terms)
    if not has_course_hint and not image_intent and not ("show" in q.split() and any(x in q.split() for x in ("college", "building", "facility", "facilities"))):
        return None
    if fee_intent and not has_course_hint:
        return None
    courses = (await db.execute(select(AcademicCourse).where(
        AcademicCourse.college_id == college_id, AcademicCourse.active_status.is_(True),
        AcademicCourse.verification_status.in_(["APPROVED", "VERIFIED"]),
    ))).scalars().all()
    semester = _requested_semester(prompt)
    requested_year = _requested_academic_year(prompt)
    q_tokens = set(q.split())
    requested_category = next((category for terms, category in (
        ({"boys", "boy"}, "BOYS"), ({"tfw"}, "TFW"), ({"girls", "girl"}, "GIRLS"),
    ) if q_tokens & terms), None)
    matching_courses = _course_matches(q + " " + context_norm, courses)
    course = matching_courses[0] if len(matching_courses) == 1 else None
    if fee_intent and course:
        fee_type = "SEMESTER" if semester else next((kind for term, kind in (
            ("annual", "ANNUAL"), ("yearly", "ANNUAL"), ("per year", "ANNUAL"),
            ("tuition", "TUITION"), ("admission", "ADMISSION"), ("registration", "REGISTRATION"),
            ("examination", "EXAMINATION"), ("total", "TOTAL"),
        ) if term in prompt.lower()), None)
        if not fee_type:
            return {"message_text": f"Which semester or fee type do you mean for {course.course_name}? I can only provide amounts listed in this college's verified fee catalogue.",
                    "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        stmt = select(AcademicFee).where(
            AcademicFee.college_id == college_id,
            AcademicFee.course_id == course.id,
            AcademicFee.semester_number == semester if semester else AcademicFee.semester_number.is_(None),
            AcademicFee.fee_type == fee_type,
            AcademicFee.verification_status.in_(["APPROVED", "VERIFIED"]),
            or_(AcademicFee.effective_from.is_(None), AcademicFee.effective_from <= date.today()),
            or_(AcademicFee.effective_until.is_(None), AcademicFee.effective_until >= date.today()),
        )
        if requested_category:
            stmt = stmt.where(AcademicFee.student_category.in_([requested_category, "ALL"]))
        if requested_year:
            stmt = stmt.where(AcademicFee.academic_year == requested_year)
        stmt = stmt.order_by(AcademicFee.academic_year.desc().nullslast(), AcademicFee.effective_from.desc().nullslast())
        fees = (await db.execute(stmt)).scalars().all()
        if fees and not requested_category:
            categories = {fee.student_category for fee in fees if fee.student_category not in (None, "ALL")}
            if categories:
                return {"message_text": f"Which student category do you mean for {course.course_name} (Boys, TFW, or Girls)? I won't assume a fee category.",
                        "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        if fees:
            # If multiple approved academic years exist and no year was requested,
            # only answer from the most recent currently-effective year.
            chosen_year = requested_year or next((fee.academic_year for fee in fees if fee.academic_year), None)
            if chosen_year:
                fees = [fee for fee in fees if fee.academic_year == chosen_year]
            currency = fees[0].currency
            format_amount = lambda amount: f"{currency} {amount:,.2f}" if currency != "INR" else f"₹{amount:,.2f}"
            lines = []
            for fee in fees:
                label = fee.component_name or fee.fee_type.title()
                if requested_category and fee.student_category not in (None, "ALL"):
                    label = f"{label} ({fee.student_category.title()})"
                lines.append(f"- {label}: {format_amount(fee.fee_amount)}")
            year = f" · Academic year {chosen_year}" if chosen_year else ""
            college_name = await db.scalar(select(College.name).where(College.id == college_id))
            heading = f"{college_name} – " if college_name else ""
            detail = f"Semester {semester}" if semester else fee_type.title()
            category_label = f" · Category: {requested_category.title()}" if requested_category else ""
            text = f"**{heading}{course.course_name} {detail} Fee**{category_label}{year}\n\n" + "\n".join(lines) + f"\n\nFee type: {fees[0].fee_type.title()} · Verification: {fees[0].verification_status.title()}"
            return {"message_text": text, "answer_source_type": "ADMIN_VERIFIED", "is_verified": True,
                    "source_citations": [{"title": "College fee schedule", "source_type": "ADMIN_VERIFIED",
                                          **({"page_number": fee.source_page} if fee.source_page else {}),
                                          **({"source_document_id": str(fee.source_document)} if fee.source_document else {})} for fee in fees]}
        requested = f"Semester {semester}" if semester else fee_type.title()
        return {"message_text": f"I don't have a verified {requested} fee for {course.course_name} in this college's catalogue.",
                "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}

    if fee_intent and len(matching_courses) > 1:
        options = ", ".join(course.course_name for course in matching_courses)
        return {"message_text": f"I found more than one matching course ({options}). Please specify the full course name; I won't guess a fee amount.",
                "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}

    if fee_intent and has_course_hint:
        return {"message_text": "I couldn't match that to a verified course and fee record in this college's catalogue, so I can't provide a verified amount.",
                "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}

    if course:
        requested_field = next((field for term, field in (("eligibility", "eligibility"), ("duration", "duration"), ("syllabus", "syllabus_information")) if term in q), None)
        if requested_field:
            value = getattr(course, requested_field)
            if not value:
                return {"message_text": f"No verified {requested_field.replace('_', ' ')} information is registered for {course.course_name} at this college.", "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
            return {"message_text": f"**{course.course_name} · {requested_field.replace('_', ' ').title()}**\n\n{value}", "answer_source_type": "ADMIN_VERIFIED", "is_verified": True, "source_citations": [_course_citation(course)]}

    if _is_course_listing_question(q) or ("does this college" in q and any(x in q for x in ("course", "program", "branch", "degree", "diploma"))):
        if not courses:
            return {"message_text": "No approved courses are currently listed for this college.", "answer_source_type": "NO_RELIABLE_INFORMATION", "is_verified": False, "source_citations": []}
        lines = [f"• {c.course_name}" + (f" ({c.course_abbreviation})" if c.course_abbreviation else "") for c in courses]
        return {"message_text": "**Approved courses available at this college**\n\n" + "\n".join(lines),
                "answer_source_type": "ADMIN_VERIFIED", "is_verified": True,
                "source_citations": [_course_citation(course) for course in courses]}

    college = await db.get(College, college_id)
    college_aliases = [getattr(college, "name", ""), getattr(college, "short_name", "")] if college else []
    image_words = ("photo", "photos", "picture", "pictures", "image", "images", "gallery", "galleries", "event", "events", "campus", "library", "libraries", "laboratory", "laboratories", "lab", "labs", "hostel", "hostels", "canteen", "canteens", "auditorium", "auditoriums", "classroom", "classrooms", "entrance", "sports", "festival", "festivals", "workshop", "workshops", "seminar", "seminars", "admission", "admissions", "admin", "faculty", "building", "buildings", "facility", "facilities", "looks")
    asks_to_show_college = "show" in q.split() and any(_norm(alias) and _norm(alias) in q for alias in college_aliases)
    if any(x in q.split() for x in image_words) or asks_to_show_college or ("show" in q.split() and any(x in q.split() for x in ("college", "building", "facility", "facilities"))):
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
