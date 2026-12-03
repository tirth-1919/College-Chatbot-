"""Access checks for public branding and protected accreditation documents."""

from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.api.v1.colleges import get_college_asset, get_college_gallery_asset


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Session:
    def __init__(self, college):
        self.college = college

    async def execute(self, _statement):
        return _Result(self.college)

    async def scalar(self, _statement):
        return self.row


@pytest.mark.asyncio
async def test_approval_pdf_requires_authentication(monkeypatch):
    college_id = uuid.uuid4()
    college = SimpleNamespace(
        id=college_id,
        approval_document_url=f"/api/v1/colleges/assets/{college_id}/approval_123.pdf",
        logo_url=None,
        cover_image_url=None,
        favicon_url=None,
    )
    monkeypatch.setattr(
        "app.api.v1.colleges.document_storage_service.get_profile_asset_bytes",
        AsyncMock(return_value=b"pdf"),
    )

    with pytest.raises(HTTPException) as exc:
        await get_college_asset(college_id, "approval_123.pdf", None, _Session(college))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_public_logo_is_served_only_when_referenced_by_college(monkeypatch):
    college_id = uuid.uuid4()
    college = SimpleNamespace(
        id=college_id,
        approval_document_url=None,
        logo_url=f"/api/v1/colleges/assets/{college_id}/logo_a1.png",
        cover_image_url=None,
        favicon_url=None,
    )
    read_asset = AsyncMock(return_value=b"png")
    monkeypatch.setattr("app.api.v1.colleges.document_storage_service.get_profile_asset_bytes", read_asset)

    response = await get_college_asset(college_id, "logo_a1.png", None, _Session(college))
    assert response.media_type == "image/png"
    read_asset.assert_awaited_once()

    with pytest.raises(HTTPException) as exc:
        await get_college_asset(college_id, "unreferenced.png", None, _Session(college))
    assert exc.value.status_code == 404
    read_asset.assert_awaited_once()


@pytest.mark.asyncio
async def test_gallery_binary_is_only_served_for_published_database_row(monkeypatch):
    college_id = uuid.uuid4()
    image_id = uuid.uuid4()
    filename = f"{image_id}.png"
    session = _Session(None)
    session.row = SimpleNamespace(id=image_id)
    read_asset = AsyncMock(return_value=b"png")
    monkeypatch.setattr("app.api.v1.colleges.set_rls_context", AsyncMock())
    monkeypatch.setattr("app.api.v1.colleges.document_storage_service.get_file_bytes", read_asset)

    response = await get_college_gallery_asset(college_id, filename, session)
    assert response.media_type == "image/png"
    read_asset.assert_awaited_once_with(
        college_id, f"assets/{college_id}/gallery/{filename}"
    )

    session.row = None
    with pytest.raises(HTTPException) as exc:
        await get_college_gallery_asset(college_id, filename, session)
    assert exc.value.status_code == 404
    read_asset.assert_awaited_once()
