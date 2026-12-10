"""Regression tests for universal college discovery and blank-response guards."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.college import College
from app.repositories.college_repository import CollegeRepository


def _make_college(name: str, slug: str, domain: str, status: str = "APPROVED", is_active: bool = True) -> College:
    return College(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        official_domain=domain,
        contact_email=f"admin@{domain}",
        status=status,
        is_active=is_active,
    )


@pytest.mark.asyncio
async def test_dynamic_college_discovery_supports_acronyms_fuzzy_and_states():
    ait = _make_college("Ahmedabad Institute of Technology", "ait", "aitindia.in", "APPROVED", True)
    pending_col = _make_college("Alpha Institute of Tech", "alpha-inst", "alphainst.edu", "PENDING", True)
    inactive_col = _make_college("Closed Engineering College", "closed-eng", "closed.edu", "APPROVED", False)

    scalars = MagicMock()
    scalars.all.return_value = [ait, pending_col, inactive_col]
    result = MagicMock()
    result.scalars.return_value = scalars
    session = AsyncMock()
    session.execute = AsyncMock(return_value=result)

    repo = CollegeRepository(session)

    # Exact acronym
    acronym_matches = await repo.discover_colleges("AIT")
    assert acronym_matches and acronym_matches[0][0].id == ait.id
    assert acronym_matches[0][2] == "VERIFIED_ACTIVE"

    # Fuzzy spelling variation
    fuzzy_matches = await repo.discover_colleges("Ahemdabad Institute of Tech")
    assert any(m[0].id == ait.id for m in fuzzy_matches)

    # Unverified (PENDING + active)
    pending_matches = await repo.discover_colleges("Alpha Institute of Tech")
    assert pending_matches and pending_matches[0][2] == "UNVERIFIED"

    # Inactive
    inactive_matches = await repo.discover_colleges("Closed Engineering College")
    assert inactive_matches and inactive_matches[0][2] == "INACTIVE_OR_UNAPPROVED"

    # Unregistered
    none_matches = await repo.discover_colleges("Completely Nonexistent University 999")
    assert none_matches == []
