"""Tenant-scoped retrieval for approved Admin Structured Facts."""

import re
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.knowledge import ExtractedFact
from app.services.question_intent_service import (
    canonical_search_terms,
    classify_question,
    specific_facility_terms,
)
from app.services.content_eligibility import is_synthetic_content


@dataclass(frozen=True)
class FactMatch:
    fact: ExtractedFact
    title: str
    page_number: int | None
    score: int

    def citation(self) -> dict:
        citation: dict[str, Any] = {
            "title": self.title,
            "source_name": self.title,
            "source_type": "ADMIN_VERIFIED",
            "fact_id": str(self.fact.id),
            "source_record_id": str(self.fact.id),
        }
        if self.page_number is not None:
            citation["page_number"] = self.page_number
        if self.fact.source_type.upper() == "PDF":
            citation["source_document_id"] = str(self.fact.source_id)
        return citation


@dataclass(frozen=True)
class FactRetrieval:
    matches: List[FactMatch]
    conflicts: List[List[FactMatch]]


def _fact_key(fact: ExtractedFact) -> str:
    return re.sub(r"\W+", " ", fact.fact_key.casefold(), flags=re.UNICODE).strip()


def _is_financial_fact(fact: ExtractedFact) -> bool:
    text = f"{fact.category} {fact.fact_key} {fact.fact_value}"
    terms = canonical_search_terms(text, intent="general")
    return bool(terms & {
        "fee", "fees", "tuition", "deposit", "deposits", "cost", "charge",
        "charges", "amount", "scholarship",
    }) or bool(re.search(r"₹|\b(?:INR|Rs\.?)\s*\d", text, re.IGNORECASE))


async def retrieve_approved_facts(
    session: AsyncSession,
    college_id: uuid.UUID,
    query: str,
    limit: int = 8,
) -> FactRetrieval:
    """Return only this tenant's Admin-approved facts relevant to the question."""
    statement = select(ExtractedFact).where(
        ExtractedFact.college_id == college_id,
        ExtractedFact.verification_status == "ADMIN_VERIFIED",
    )
    rows = (await session.execute(statement)).scalars().all()
    query_terms = canonical_search_terms(query)
    query_intent = classify_question(query)
    facility_focus_terms = (
        specific_facility_terms(query) if query_intent == "facility" else set()
    )
    if not query_terms:
        return FactRetrieval(matches=[], conflicts=[])

    ranked: List[tuple[ExtractedFact, int]] = []
    for fact in rows:
        if query_intent == "facility" and _is_financial_fact(fact):
            continue
        fact_terms = canonical_search_terms(
            f"{fact.category} {fact.fact_key} {fact.fact_value}",
            intent="general",
        )
        if facility_focus_terms and not facility_focus_terms.intersection(fact_terms):
            continue
        overlap = query_terms & fact_terms
        if overlap:
            ranked.append((fact, len(overlap)))
    ranked.sort(key=lambda item: (-item[1], item[0].fact_key.casefold(), str(item[0].id)))

    grouped: Dict[str, List[tuple[ExtractedFact, int]]] = {}
    seen_values: set[tuple[str, str, str]] = set()
    for fact, score in ranked:
        normalized_value = re.sub(r"\s+", " ", fact.fact_value.casefold()).strip()
        identity = (fact.category.casefold(), _fact_key(fact), normalized_value)
        if identity in seen_values:
            continue
        seen_values.add(identity)
        grouped.setdefault(f"{fact.category.casefold()}::{_fact_key(fact)}", []).append((fact, score))

    conflict_group_keys = [
        key for key, group in grouped.items()
        if len({re.sub(r"\s+", " ", item[0].fact_value.casefold()).strip() for item in group}) > 1
    ]
    conflict_key_set = set(conflict_group_keys)
    conflict_groups = [grouped[key] for key in conflict_group_keys]
    selected_all = [
        (fact, score)
        for key, group in grouped.items()
        if key not in conflict_key_set
        for fact, score in group
    ]
    selected_all.sort(key=lambda item: (-item[1], item[0].fact_key.casefold(), str(item[0].id)))
    selected = selected_all

    pdf_ids = {
        fact.source_id for fact, _ in selected
        if fact.source_type.upper() == "PDF"
    }
    pdf_ids.update(
        fact.source_id for group in conflict_groups for fact, _ in group
        if fact.source_type.upper() == "PDF"
    )
    document_names: Dict[uuid.UUID, str] = {}
    eligible_pdf_ids: set[uuid.UUID] = set()
    if pdf_ids:
        documents = await session.execute(
            select(Document.id, Document.original_filename, Document.title, Document.processing_status).where(
                Document.college_id == college_id,
                Document.id.in_(pdf_ids),
            )
        )
        for document_id, filename, title, processing_status in documents.all():
            if processing_status in {"FAILED", "DELETED"} or is_synthetic_content(filename, title):
                continue
            eligible_pdf_ids.add(document_id)
            document_names[document_id] = filename

    def fact_is_eligible(fact: ExtractedFact) -> bool:
        if is_synthetic_content(fact.category, fact.fact_key, fact.fact_value):
            return False
        return fact.source_type.upper() != "PDF" or fact.source_id in eligible_pdf_ids

    selected = [(fact, score) for fact, score in selected if fact_is_eligible(fact)]
    filtered_conflict_groups = [
        [(fact, score) for fact, score in group if fact_is_eligible(fact)]
        for group in conflict_groups
    ]
    conflict_groups = []
    for group in filtered_conflict_groups:
        distinct_values = {re.sub(r"\s+", " ", fact.fact_value.casefold()).strip() for fact, _ in group}
        if len(distinct_values) > 1:
            conflict_groups.append(group)
        else:
            selected.extend(group)
    selected.sort(key=lambda item: (-item[1], item[0].fact_key.casefold(), str(item[0].id)))
    selected = selected[:limit]

    def make_match(fact: ExtractedFact, score: int) -> FactMatch:
        page = re.search(r"\bpage\s+(\d+)\b", fact.fact_key, re.IGNORECASE)
        if fact.source_type.upper() == "PDF":
            title = document_names.get(fact.source_id, "Approved PDF knowledge")
        else:
            title = fact.fact_key.strip() or "Admin Structured Fact"
        return FactMatch(
            fact=fact,
            title=title,
            page_number=int(page.group(1)) if page else None,
            score=score,
        )

    matches = [make_match(fact, score) for fact, score in selected]
    conflicts = [
        [make_match(fact, score) for fact, score in group]
        for group in conflict_groups
    ]
    return FactRetrieval(matches=matches, conflicts=conflicts)
