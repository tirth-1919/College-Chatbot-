"""College Tenant Database Repository.

Provides encapsulated data access logic for College tenants.
"""

import difflib
import re
import uuid
from typing import List, Optional, Sequence, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.college import College


class CollegeRepository:
    """Data access repository for college tenants."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(self, college_id: uuid.UUID) -> Optional[College]:
        """Fetches a college by unique UUID identifier."""
        result = await self.session.execute(select(College).where(College.id == college_id))
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Optional[College]:
        """Fetches a college by URL-safe slug."""
        result = await self.session.execute(select(College).where(College.slug == slug.lower().strip()))
        return result.scalar_one_or_none()

    async def get_by_domain(self, domain: str) -> Optional[College]:
        """Fetches a college by official domain name."""
        result = await self.session.execute(
            select(College).where(College.official_domain == domain.lower().strip())
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> Optional[College]:
        """Fetches a college by official contact email."""
        result = await self.session.execute(
            select(College).where(College.contact_email == email.lower().strip())
        )
        return result.scalar_one_or_none()

    async def find_by_query(self, query_str: str) -> Optional[College]:
        """Finds a college matching query by slug, domain, email, or UUID string."""
        q = query_str.lower().strip()
        try:
            cid = uuid.UUID(q)
            by_id = await self.get_by_id(cid)
            if by_id:
                return by_id
        except ValueError:
            pass

        by_slug = await self.get_by_slug(q)
        if by_slug:
            return by_slug

        by_domain = await self.get_by_domain(q)
        if by_domain:
            return by_domain

        by_email = await self.get_by_email(q)
        if by_email:
            return by_email

        return None

    async def list_colleges(
        self,
        only_approved: bool = True,
        limit: int = 50,
        offset: int = 0,
        college_ids: Optional[Sequence[uuid.UUID]] = None,
    ) -> List[College]:
        """Lists colleges with optional approval filtering."""
        query = select(College).order_by(College.name.asc()).limit(limit).offset(offset)
        if only_approved:
            query = query.where(College.status == "APPROVED", College.is_active.is_(True))
        if college_ids is not None:
            query = query.where(College.id.in_(college_ids))
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def discover_colleges(
        self, query_str: str, limit: int = 5
    ) -> List[Tuple[College, float, str]]:
        """Dynamically rank registered colleges by name, acronym, slug, domain, or fuzzy match."""
        raw = (query_str or "").strip().lower()
        if not raw:
            return []
        tokens = [t for t in re.split(r"[^a-z0-9]+", raw) if t]

        result = await self.session.execute(select(College).order_by(College.name.asc()))
        all_colleges = list(result.scalars().all())
        ranked: List[Tuple[College, float, str]] = []

        for college in all_colleges:
            name_lower = (college.name or "").lower()
            slug_lower = (college.slug or "").lower()
            domain_lower = (college.official_domain or "").lower()
            words = [w for w in re.split(r"[^a-z0-9]+", name_lower) if len(w) > 1]
            acronym = "".join(w[0] for w in words if w not in {"of", "and", "the", "for", "in"})

            score = 0.0
            if raw == slug_lower or raw == name_lower or raw == domain_lower or (acronym and raw == acronym):
                score = 1.0
            elif raw in name_lower or raw in slug_lower or raw in domain_lower:
                score = 0.88
            elif acronym and acronym in tokens:
                score = 0.85
            else:
                name_ratio = difflib.SequenceMatcher(None, raw, name_lower).ratio()
                slug_ratio = difflib.SequenceMatcher(None, raw, slug_lower).ratio()
                acro_ratio = difflib.SequenceMatcher(None, raw, acronym).ratio() if acronym else 0.0
                token_overlap = (
                    sum(1 for t in tokens if len(t) >= 3 and (t in name_lower or t in slug_lower))
                    / max(len(tokens), 1)
                )
                score = max(name_ratio, slug_ratio, acro_ratio * 0.9, token_overlap * 0.85)

            if score >= 0.55:
                if college.status == "APPROVED" and college.is_active:
                    state = "VERIFIED_ACTIVE"
                elif college.status == "PENDING" and college.is_active:
                    state = "UNVERIFIED"
                else:
                    state = "INACTIVE_OR_UNAPPROVED"
                ranked.append((college, round(score, 3), state))

        ranked.sort(key=lambda item: (-item[1], item[0].name.lower()))
        return ranked[:limit]

    async def create(self, college: College) -> College:
        """Persists a new college tenant."""
        self.session.add(college)
        await self.session.flush()
        return college

    async def update(self, college: College) -> College:
        """Flushes updates on an existing college tenant."""
        await self.session.flush()
        return college

