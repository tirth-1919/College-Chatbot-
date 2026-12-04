from importlib import import_module
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services.crawler_service import WebsiteCrawlerService


@pytest.mark.asyncio
async def test_fetch_sitemap_urls_parses_well_formed_xml(monkeypatch):
    sitemap_url = "https://college.example/sitemap.xml"
    page_url = "https://college.example/admissions"
    response = httpx.Response(
        200,
        content=(
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://college.example/admissions</loc></url>"
            b"</urlset>"
        ),
    )
    client = AsyncMock()
    client.get.return_value = response
    crawler_module = import_module("app.services.crawler_service")
    monkeypatch.setattr(
        crawler_module, "validate_url_security", lambda url: url
    )

    urls = await WebsiteCrawlerService()._fetch_sitemap_urls(
        client, sitemap_url, "college.example", None
    )

    assert urls == [page_url]
    client.get.assert_awaited_once_with(sitemap_url)


@pytest.mark.asyncio
async def test_fetch_sitemap_urls_rejects_dtd_and_entity_declarations(monkeypatch):
    sitemap_url = "https://college.example/sitemap.xml"
    response = httpx.Response(
        200,
        content=(
            b'<!DOCTYPE urlset [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>&secret;</loc></url></urlset>"
        ),
    )
    client = AsyncMock()
    client.get.return_value = response
    crawler_module = import_module("app.services.crawler_service")
    monkeypatch.setattr(
        crawler_module, "validate_url_security", lambda url: url
    )

    urls = await WebsiteCrawlerService()._fetch_sitemap_urls(
        client, sitemap_url, "college.example", None
    )

    assert urls == []
    client.get.assert_awaited_once_with(sitemap_url)
