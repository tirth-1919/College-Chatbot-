"""Security regression tests for crawler TLS verification and error reporting."""

import ssl
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.crawler_service import WebsiteCrawlerService


@pytest.mark.asyncio
async def test_crawler_reports_tls_certificate_error_explicitly():
    service = WebsiteCrawlerService()
    mock_client = AsyncMock()
    mock_client.get = AsyncMock(
        side_effect=ssl.SSLCertVerificationError(1, "certificate verify failed: certificate has expired")
    )

    with patch("app.services.crawler_service.validate_url_security"), patch(
        "app.services.crawler_service.is_url_in_college_domain", return_value=True
    ):
        res = await service._fetch_url_safely(
            mock_client,
            "https://aitindia.in/",
            "aitindia.in",
            None,
        )

    assert res["success"] is False
    assert res.get("error_type") == "TLS_CERTIFICATE_ERROR"
    assert "TLS certificate verification failed" in res["error"]
