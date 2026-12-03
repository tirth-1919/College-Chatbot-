"""Supabase Private Storage Service.

Manages private, encrypted storage of institutional documents in Supabase Storage
with tenant-scoped directory paths and short-lived signed URLs.
"""

import logging
from pathlib import Path
from typing import Optional
import uuid

from app.core.config import settings

logger = logging.getLogger("college_chatbot.storage")


class DocumentStorageService:
    """Interface for private document storage operations."""

    def __init__(self):
        self.bucket_name = settings.SUPABASE_STORAGE_BUCKET_DOCS
        self.supabase_url = settings.SUPABASE_URL
        self.service_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self._supabase_client = None

    @property
    def is_supabase_configured(self) -> bool:
        """Checks if real Supabase Cloud credentials are configured."""
        return (
            self.supabase_url
            and not self.supabase_url.startswith("https://placeholder")
            and self.service_key
            and not self.service_key.startswith("placeholder")
        )

    def _get_supabase(self):
        """Lazy initialization of Supabase client."""
        if self._supabase_client is None and self.is_supabase_configured:
            try:
                import importlib
                supabase_mod = importlib.import_module("supabase")
                create_client = getattr(supabase_mod, "create_client")
                self._supabase_client = create_client(self.supabase_url, self.service_key)
            except Exception as e:
                logger.error("Could not initialize configured Supabase Storage client: %s", str(e))
        if self.is_supabase_configured and self._supabase_client is None:
            raise RuntimeError("Supabase Storage is configured but the client could not be initialized.")
        return self._supabase_client

    def build_storage_path(self, college_id: uuid.UUID, document_id: uuid.UUID) -> str:
        """Generates tenant-scoped relative storage path."""
        return f"{college_id}/{document_id}.pdf"

    @staticmethod
    def _validate_tenant_path(college_id: uuid.UUID, storage_path: str) -> str:
        """Reject absolute, traversal, and cross-tenant object paths."""
        if not storage_path or "\\" in storage_path:
            raise ValueError("Invalid storage path.")
        parts = storage_path.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("Invalid storage path.")
        if len(parts) == 2 and parts[0] == str(college_id):
            return storage_path
        if len(parts) in {3, 4} and parts[0] == "assets" and parts[1] == str(college_id):
            return storage_path
        raise ValueError("Storage path does not belong to the requested college.")

    async def upload_gallery_image(
        self, college_id: uuid.UUID, image_id: uuid.UUID, file_bytes: bytes, mime_type: str
    ) -> str:
        """Upload a validated gallery image into the college's private Storage path."""
        if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise ValueError("Unsupported gallery image type.")
        extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime_type]
        storage_path = f"assets/{college_id}/gallery/{image_id}.{extension}"
        supabase = self._get_supabase()
        if not supabase:
            raise RuntimeError("Supabase Storage is required for gallery images.")
        try:
            supabase.storage.from_(self.bucket_name).upload(
                path=storage_path,
                file=file_bytes,
                file_options={"content-type": mime_type, "upsert": "false"},
            )
        except Exception as exc:
            logger.error("Supabase gallery image upload failed for %s: %s", storage_path, str(exc))
            raise RuntimeError("Gallery image could not be uploaded to cloud storage.") from exc
        return storage_path

    async def upload_profile_asset(
        self,
        college_id: uuid.UUID,
        filename: str,
        file_bytes: bytes,
        mime_type: str,
    ) -> str:
        """Store a college branding/accreditation asset in Supabase Storage."""
        safe_filename = Path(filename).name
        if safe_filename != filename or not safe_filename:
            raise ValueError("Invalid profile asset filename.")

        storage_path = f"assets/{college_id}/{safe_filename}"
        supabase = self._get_supabase()
        if supabase:
            try:
                supabase.storage.from_(self.bucket_name).upload(
                    path=storage_path,
                    file=file_bytes,
                    file_options={"content-type": mime_type, "upsert": "false"},
                )
                logger.info("Uploaded profile asset %s to Supabase bucket %s", storage_path, self.bucket_name)
                return storage_path
            except Exception as exc:
                logger.error("Supabase profile asset upload failed for %s: %s", storage_path, str(exc))
                raise RuntimeError("Profile asset could not be uploaded to cloud storage.") from exc

        raise RuntimeError("Supabase Storage is required for permanent college assets.")

    async def get_profile_asset_bytes(self, college_id: uuid.UUID, filename: str) -> bytes:
        """Read a profile asset from Supabase Storage."""
        safe_filename = Path(filename).name
        if safe_filename != filename or not safe_filename:
            raise FileNotFoundError("Profile asset not found.")

        storage_path = f"assets/{college_id}/{safe_filename}"
        supabase = self._get_supabase()
        if supabase:
            try:
                data = supabase.storage.from_(self.bucket_name).download(storage_path)
                if data:
                    return data
            except Exception as exc:
                logger.warning("Supabase Storage profile asset download failed for %s: %s", storage_path, str(exc))
                raise FileNotFoundError("Profile asset was not found in Supabase Storage.") from exc
        raise RuntimeError("Supabase Storage is required for permanent college assets.")

    def check_health(self) -> bool:
        """Check that the configured private storage backend is usable."""
        client = self._get_supabase()
        if not client:
            return False
        # A metadata list is read-only and verifies access to the configured
        # private bucket without exposing credentials or object contents.
        client.storage.from_(self.bucket_name).list(path="", options={"limit": 1})
        return True

    def get_bucket_usage(self) -> Optional[dict]:
        """Count objects and sum their reported byte sizes in the configured bucket."""
        supabase = self._get_supabase()
        if not supabase:
            return None

        bucket = supabase.storage.from_(self.bucket_name)
        pending_paths = [""]
        object_count = 0
        storage_bytes = 0
        size_is_complete = True

        while pending_paths:
            path = pending_paths.pop()
            offset = 0
            while True:
                items = bucket.list(
                    path=path,
                    options={"limit": 100, "offset": offset},
                )
                for item in items:
                    name = item.get("name", "")
                    child_path = f"{path}/{name}".strip("/")
                    if item.get("id") is None:
                        if name:
                            pending_paths.append(child_path)
                        continue

                    object_count += 1
                    metadata = item.get("metadata")
                    size = metadata.get("size") if isinstance(metadata, dict) else None
                    if size is None:
                        size_is_complete = False
                    else:
                        storage_bytes += int(size)

                if len(items) < 100:
                    break
                offset += len(items)

        return {
            "object_count": object_count,
            "storage_bytes": storage_bytes if size_is_complete else None,
        }

    async def upload_file(
        self,
        college_id: uuid.UUID,
        document_id: uuid.UUID,
        file_bytes: bytes,
        mime_type: str = "application/pdf",
    ) -> str:
        """Uploads a PDF file into private storage.

        Returns:
            Relative storage path string.
        """
        storage_path = self.build_storage_path(college_id, document_id)

        # 1. Upload to Supabase when configured. Never report a cloud upload as
        # successful after silently writing only to the local development disk.
        supabase = self._get_supabase()
        if supabase:
            try:
                supabase.storage.from_(self.bucket_name).upload(
                    path=storage_path,
                    file=file_bytes,
                    # A collision must fail rather than overwrite an existing
                    # document object; this also makes post-upload cleanup safe.
                    file_options={"content-type": mime_type, "upsert": "false"},
                )
                logger.info("Uploaded document %s to Supabase Storage bucket %s", storage_path, self.bucket_name)
                return storage_path
            except Exception as e:
                logger.error("Supabase Storage upload failed for bucket %s path %s: %s", self.bucket_name, storage_path, str(e))
                raise RuntimeError("Document could not be uploaded to private storage.") from e

        raise RuntimeError("Supabase Storage is required for permanent documents.")

    async def get_file_bytes(self, college_id: uuid.UUID, storage_path: str) -> bytes:
        """Retrieves raw binary file content for text and OCR processing."""
        storage_path = self._validate_tenant_path(college_id, storage_path)
        # 1. Attempt Supabase Storage Download
        supabase = self._get_supabase()
        if supabase:
            try:
                data = supabase.storage.from_(self.bucket_name).download(storage_path)
                if data:
                    return data
            except Exception as e:
                logger.warning("Supabase Storage download failed for bucket %s path %s: %s", self.bucket_name, storage_path, str(e))
                raise FileNotFoundError(
                    f"Document binary not found in configured storage bucket '{self.bucket_name}'."
                ) from e
            raise FileNotFoundError(
                f"Document binary not found in configured storage bucket '{self.bucket_name}'."
            )

        raise RuntimeError("Supabase Storage is required to read permanent documents.")

    async def get_signed_url(
        self,
        college_id: uuid.UUID,
        storage_path: str,
        expires_in: int = 3600,
    ) -> str:
        """Generates a short-lived signed URL for authorized viewing or downloading.

        Default expiration: 3600 seconds (1 hour).
        """
        storage_path = self._validate_tenant_path(college_id, storage_path)
        supabase = self._get_supabase()
        if supabase:
            try:
                signed = supabase.storage.from_(self.bucket_name).create_signed_url(
                    path=storage_path,
                    expires_in=expires_in,
                )
                if isinstance(signed, dict) and "signedURL" in signed:
                    return signed["signedURL"]
            except Exception as e:
                logger.warning("Supabase signed URL generation failed: %s", str(e))
                raise FileNotFoundError(
                    f"Document object was not found in configured storage bucket '{self.bucket_name}'."
                ) from e

            raise RuntimeError("Supabase did not return a signed URL for the stored document.")

        raise RuntimeError("Supabase Storage is required to create document download URLs.")

    async def delete_file(self, college_id: uuid.UUID, storage_path: str) -> bool:
        """Permanently removes a document file from private storage."""
        storage_path = self._validate_tenant_path(college_id, storage_path)
        deleted = False

        supabase = self._get_supabase()
        if supabase:
            try:
                supabase.storage.from_(self.bucket_name).remove([storage_path])
                deleted = True
            except Exception as e:
                logger.warning("Supabase Storage delete failed: %s", str(e))
                return False

        if not supabase:
            raise RuntimeError("Supabase Storage is required to delete permanent documents.")

        return deleted


# Singleton instance
document_storage_service = DocumentStorageService()

