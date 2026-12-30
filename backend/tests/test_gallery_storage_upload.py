"""Gallery Storage API tests that mock all database and cloud writes."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
import uuid

import pytest
from fastapi import HTTPException
from PIL import Image
from starlette.datastructures import UploadFile

from app.api.v1.academic_admin import upload_gallery_image


class _Session:
    def __init__(self):
        self.items = []
        self.committed = False

    def add(self, item):
        self.items.append(item)

    async def flush(self):
        return None

    async def commit(self):
        self.committed = True


def _png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_gallery_upload_stores_cloud_path_and_pending_db_metadata(monkeypatch):
    college_id = uuid.uuid4()
    session = _Session()
    context = SimpleNamespace(
        college=SimpleNamespace(id=college_id),
        user=SimpleNamespace(id=uuid.uuid4()),
        session=session,
    )
    upload = AsyncMock()
    monkeypatch.setattr("app.api.v1.academic_admin.document_storage_service.upload_gallery_image", upload)
    upload.return_value = f"assets/{college_id}/gallery/unused.png"
    file = UploadFile(filename="ignored.png", file=BytesIO(_png_bytes()))

    response = await upload_gallery_image(file, "Campus", "EVENTS", None, "Open Day", None, context)

    gallery_row = next(item for item in session.items if item.__class__.__name__ == "CollegeGalleryImage")
    assert session.committed is True
    assert gallery_row.college_id == college_id
    assert gallery_row.verification_status == "PENDING"
    assert gallery_row.is_active is False
    assert gallery_row.image_url.endswith(".png")
    assert response.data["image_url"] == gallery_row.image_url
    upload.assert_awaited_once()


@pytest.mark.asyncio
async def test_gallery_upload_rejects_non_image_before_cloud_call(monkeypatch):
    upload = AsyncMock()
    monkeypatch.setattr("app.api.v1.academic_admin.document_storage_service.upload_gallery_image", upload)
    file = UploadFile(filename="wrong.pdf", file=BytesIO(b"%PDF-1.7"))
    context = SimpleNamespace(
        college=SimpleNamespace(id=uuid.uuid4()),
        user=SimpleNamespace(id=uuid.uuid4()),
        session=_Session(),
    )

    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await upload_gallery_image(file, "Bad", "OTHER", None, None, None, context)
    assert exc.value.status_code == 400
    upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_gallery_upload_rejects_crafted_int32_tiff_before_storage(monkeypatch):
    image = Image.new("I", (1, 1))
    image.putpixel((0, 0), -(2**31))
    stream = BytesIO()
    image.save(stream, format="TIFF")
    image.close()

    upload = AsyncMock()
    monkeypatch.setattr("app.api.v1.academic_admin.document_storage_service.upload_gallery_image", upload)
    context = SimpleNamespace(
        college=SimpleNamespace(id=uuid.uuid4()),
        user=SimpleNamespace(id=uuid.uuid4()),
        session=_Session(),
    )

    with pytest.raises(HTTPException) as exc:
        await upload_gallery_image(
            UploadFile(filename="crafted-int32.tiff", file=BytesIO(stream.getvalue())),
            "Crafted TIFF",
            "OTHER",
            None,
            None,
            None,
            context,
        )

    assert exc.value.status_code == 400
    assert "PNG, JPEG, and WebP" in exc.value.detail
    upload.assert_not_awaited()
