"""Local-only tests ensuring permanent files never fall back to server disk."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.services.storage_service import DocumentStorageService


@pytest.mark.asyncio
async def test_document_upload_fails_when_supabase_is_unavailable(monkeypatch):
    service = DocumentStorageService()
    monkeypatch.setattr(service, "_get_supabase", lambda: None)

    with pytest.raises(RuntimeError, match="Supabase Storage is required"):
        await service.upload_file(uuid.uuid4(), uuid.uuid4(), b"pdf")


@pytest.mark.asyncio
async def test_profile_asset_upload_fails_when_supabase_is_unavailable(monkeypatch):
    service = DocumentStorageService()
    monkeypatch.setattr(service, "_get_supabase", lambda: None)

    with pytest.raises(RuntimeError, match="Supabase Storage is required"):
        await service.upload_profile_asset(uuid.uuid4(), "logo.png", b"image", "image/png")


@pytest.mark.asyncio
async def test_document_read_and_signed_url_fail_without_supabase(monkeypatch):
    service = DocumentStorageService()
    monkeypatch.setattr(service, "_get_supabase", lambda: None)
    college_id = uuid.uuid4()

    with pytest.raises(RuntimeError, match="Supabase Storage is required"):
        await service.get_file_bytes(college_id, f"{college_id}/{uuid.uuid4()}.pdf")
    with pytest.raises(RuntimeError, match="Supabase Storage is required"):
        await service.get_signed_url(college_id, f"{college_id}/{uuid.uuid4()}.pdf")


@pytest.mark.asyncio
async def test_storage_rejects_cross_tenant_and_traversal_paths(monkeypatch):
    service = DocumentStorageService()
    monkeypatch.setattr(service, "_get_supabase", lambda: None)
    college_id = uuid.uuid4()

    with pytest.raises(ValueError, match="does not belong"):
        await service.get_file_bytes(college_id, f"{uuid.uuid4()}/other.pdf")
    with pytest.raises(ValueError, match="Invalid storage path"):
        await service.get_file_bytes(college_id, f"{college_id}/../other.pdf")


@pytest.mark.asyncio
async def test_signed_url_expiration_cannot_exceed_one_hour(monkeypatch):
    service = DocumentStorageService()
    monkeypatch.setattr(service, "_get_supabase", lambda: None)
    college_id = uuid.uuid4()

    with pytest.raises(ValueError, match="between 60 and 3600"):
        await service.get_signed_url(
            college_id,
            f"{college_id}/{uuid.uuid4()}.pdf",
            expires_in=3601,
        )


def test_signed_url_route_caps_expiration_at_one_hour():
    from app.main import app

    operation = app.openapi()["paths"][
        "/api/v1/college-admin/documents/{document_id}/download-url"
    ]["get"]
    expires_in = next(
        parameter
        for parameter in operation["parameters"]
        if parameter["name"] == "expires_in"
    )

    assert expires_in["schema"]["maximum"] == 3600


@pytest.mark.asyncio
async def test_raw_document_route_rejects_cross_tenant_path():
    from app.api.v1.college_admin import stream_local_document

    authenticated_college_id = uuid.uuid4()
    requested_college_id = uuid.uuid4()
    ctx = SimpleNamespace(
        college=SimpleNamespace(id=authenticated_college_id),
        session=MagicMock(),
    )

    with pytest.raises(HTTPException) as exc:
        await stream_local_document(
            college_id=requested_college_id,
            document_id=uuid.uuid4(),
            ctx=ctx,
        )

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_gallery_upload_uses_college_scoped_supabase_object_path(monkeypatch):
    service = DocumentStorageService()
    bucket = MagicMock()
    client = MagicMock()
    client.storage.from_.return_value = bucket
    monkeypatch.setattr(service, "_get_supabase", lambda: client)
    college_id, image_id = uuid.uuid4(), uuid.uuid4()

    path = await service.upload_gallery_image(college_id, image_id, b"png", "image/png")

    assert path == f"assets/{college_id}/gallery/{image_id}.png"
    bucket.upload.assert_called_once()
