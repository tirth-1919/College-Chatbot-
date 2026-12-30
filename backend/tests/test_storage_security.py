"""Security regression tests for Trusted Backend Storage Gateway and HTTP tenant isolation."""

from datetime import timedelta
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database.connection import async_engine
from app.main import app
from app.middleware.rate_limit import close_rate_limit_redis
from app.security.jwt import create_access_token
from app.services.storage_service import DocumentStorageService
from tests.config import (
    AIT_COLLEGE_ID,
    ASYNC_ADMIN_URL,
    RCTI_COLLEGE_ID,
    assert_disposable_loopback_target,
    verify_safety_guard,
)


def test_storage_gateway_uses_private_service_role_and_never_leaks_keys(monkeypatch):
    service = DocumentStorageService()
    service.supabase_url = "https://example.supabase.co"
    service._anon_key = "anon-public-key"
    service._service_role_key = "super-secret-service-role-key"

    assert "super-secret-service-role-key" not in repr(service)
    assert "anon-public-key" not in repr(service)
    assert not hasattr(service, "service_key")

    created_with = []

    def fake_create(key: str):
        created_with.append(key)
        return MagicMock()

    monkeypatch.setattr(service, "_create_client", fake_create)
    client = service._get_supabase()
    assert client is not None
    assert created_with == ["super-secret-service-role-key"]


@pytest.mark.asyncio
async def test_storage_service_authorized_crud_and_path_guards(monkeypatch):
    service = DocumentStorageService()
    bucket = MagicMock()
    bucket.upload.return_value = {"Key": "ok"}
    bucket.download.return_value = b"%PDF-1.4"
    bucket.create_signed_url.return_value = {"signedURL": "https://example.supabase.co/signed"}
    bucket.remove.return_value = [{"name": "ok"}]
    client = MagicMock()
    client.storage.from_.return_value = bucket
    monkeypatch.setattr(service, "_get_supabase", lambda: client)

    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    rcti_id = uuid.UUID(RCTI_COLLEGE_ID)
    doc_id = uuid.uuid4()

    # 1-4. Authorized AIT upload, download, signed URL, delete
    path = await service.upload_file(ait_id, doc_id, b"%PDF-1.4")
    assert path == f"{ait_id}/{doc_id}.pdf"
    assert await service.get_file_bytes(ait_id, path) == b"%PDF-1.4"
    with pytest.raises(ValueError, match="expiration must be between 60 and 3600"):
        await service.get_signed_url(ait_id, path, expires_in=999999)
    url = await service.get_signed_url(ait_id, path, expires_in=3600)
    assert url == "https://example.supabase.co/signed"
    bucket.create_signed_url.assert_called_once_with(path=path, expires_in=3600)
    assert await service.delete_file(ait_id, path) is True

    # 5-6, 10-13. Cross-tenant, nil college_id, traversal, modified object path rejected
    with pytest.raises(ValueError, match="valid non-empty college_id"):
        service.build_storage_path(uuid.UUID(int=0), doc_id)
    with pytest.raises(ValueError, match="does not belong"):
        await service.get_file_bytes(rcti_id, path)
    with pytest.raises(ValueError, match="does not belong"):
        await service.delete_file(rcti_id, path)
    with pytest.raises(ValueError, match="does not belong"):
        await service.get_signed_url(ait_id, f"{rcti_id}/{doc_id}.pdf")
    with pytest.raises(ValueError, match="Invalid storage path"):
        await service.get_file_bytes(ait_id, f"assets/{ait_id}/../../{rcti_id}/{doc_id}.pdf")
    with pytest.raises(ValueError, match="does not belong"):
        await service.get_file_bytes(ait_id, f"{ait_id}/sub/{doc_id}.pdf")


@pytest.mark.asyncio
async def test_http_document_streaming_enforces_jwt_and_tenant_isolation():
    assert verify_safety_guard().get("status") == "SAFE"
    assert_disposable_loopback_target(ASYNC_ADMIN_URL, expected_user="postgres")

    ait_id = uuid.UUID(AIT_COLLEGE_ID)
    rcti_id = uuid.UUID(RCTI_COLLEGE_ID)
    ait_admin_id = uuid.uuid4()
    rcti_admin_id = uuid.uuid4()
    ait_doc_id = uuid.uuid4()

    admin_engine = create_async_engine(ASYNC_ADMIN_URL, pool_pre_ping=True)
    try:
        async with admin_engine.begin() as conn:
            for uid, cid, email in (
                (ait_admin_id, ait_id, f"ait-storage-{ait_admin_id.hex[:8]}@example.edu"),
                (rcti_admin_id, rcti_id, f"rcti-storage-{rcti_admin_id.hex[:8]}@example.edu"),
            ):
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.users (id, email, hashed_password, full_name, role, is_active, is_verified)
                        VALUES (:id, :email, 'hash', 'Storage Tester', 'COLLEGE_ADMIN', true, true)
                        """
                    ),
                    {"id": uid, "email": email},
                )
                await conn.execute(
                    text(
                        """
                        INSERT INTO public.college_memberships (id, user_id, college_id, role_in_college, is_primary)
                        VALUES (:mid, :uid, :cid, 'ADMIN', true)
                        """
                    ),
                    {"mid": uuid.uuid4(), "uid": uid, "cid": cid},
                )
            await conn.execute(
                text(
                    """
                    INSERT INTO public.documents
                        (id, college_id, uploaded_by_user_id, original_filename, storage_path,
                         mime_type, file_size_bytes, total_pages, checksum_sha256, processing_status, category)
                    VALUES
                        (:doc_id, :cid, :uid, 'ait_secret.pdf', :path,
                         'application/pdf', 128, 1, :chk, 'PENDING_REVIEW', 'GENERAL')
                    """
                ),
                {
                    "doc_id": ait_doc_id,
                    "cid": ait_id,
                    "uid": ait_admin_id,
                    "path": f"{ait_id}/{ait_doc_id}.pdf",
                    "chk": uuid.uuid4().hex + uuid.uuid4().hex,
                },
            )

        ait_token = create_access_token(str(ait_admin_id), "COLLEGE_ADMIN", str(ait_id))
        rcti_token = create_access_token(str(rcti_admin_id), "COLLEGE_ADMIN", str(rcti_id))
        expired_token = create_access_token(
            str(ait_admin_id), "COLLEGE_ADMIN", str(ait_id), expires_delta=timedelta(minutes=-5)
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            url = f"/api/v1/college-admin/documents/raw/{ait_id}/{ait_doc_id}.pdf"
            dl_url = f"/api/v1/college-admin/documents/{ait_doc_id}/download-url"

            # 7. Missing JWT rejected
            assert (await client.get(url)).status_code == 401
            # 8. Invalid JWT rejected
            assert (await client.get(url, headers={"Authorization": "Bearer invalid.jwt.token"})).status_code == 401
            # 9. Expired JWT rejected
            assert (await client.get(url, headers={"Authorization": f"Bearer {expired_token}"})).status_code == 401

            # 5, 14. RCTI user cannot access AIT raw doc or signed URL
            assert (
                await client.get(
                    url,
                    headers={"Authorization": f"Bearer {rcti_token}", "X-College-ID": str(rcti_id)},
                )
            ).status_code == 403
            assert (
                await client.get(
                    dl_url,
                    headers={"Authorization": f"Bearer {rcti_token}", "X-College-ID": str(rcti_id)},
                )
            ).status_code == 404

            # 2, 3. Authorized AIT user succeeds
            with (
                patch(
                    "app.services.storage_service.document_storage_service.get_file_bytes",
                    new=AsyncMock(return_value=b"%PDF-1.4-ait"),
                ),
                patch(
                    "app.services.storage_service.document_storage_service.get_signed_url",
                    new=AsyncMock(return_value="https://example.supabase.co/signed-ait"),
                ),
            ):
                ok_raw = await client.get(
                    url,
                    headers={"Authorization": f"Bearer {ait_token}", "X-College-ID": str(ait_id)},
                )
                assert ok_raw.status_code == 200
                assert ok_raw.content == b"%PDF-1.4-ait"

                ok_dl = await client.get(
                    dl_url,
                    headers={"Authorization": f"Bearer {ait_token}", "X-College-ID": str(ait_id)},
                )
                assert ok_dl.status_code == 200
                assert ok_dl.json()["data"]["download_url"] == "https://example.supabase.co/signed-ait"
    finally:
        async with admin_engine.begin() as conn:
            await conn.execute(text("DELETE FROM public.documents WHERE id = :id"), {"id": ait_doc_id})
            await conn.execute(
                text("DELETE FROM public.college_memberships WHERE user_id IN (:u1, :u2)"),
                {"u1": ait_admin_id, "u2": rcti_admin_id},
            )
            await conn.execute(
                text("DELETE FROM public.users WHERE id IN (:u1, :u2)"),
                {"u1": ait_admin_id, "u2": rcti_admin_id},
            )
        await close_rate_limit_redis(app)
        await async_engine.dispose()
        await admin_engine.dispose()
