"""Unit tests for Phase 2 website crawler."""

from unittest.mock import patch

import httpx

from app.modules.scraping.crawler import (
    canonicalize_url,
    crawl_website,
    extract_internal_links,
)


def test_canonicalize_url_normalizes_trailing_slash_and_fragment():
    assert canonicalize_url("https://Example.com/about/#team") == "https://example.com/about"
    assert canonicalize_url("https://example.com/") == "https://example.com/"


def test_extract_internal_links_filters_external_and_assets_and_prioritizes():
    html = """
    <html><body>
      <a href="/blog/post-1">Blog</a>
      <a href="https://external.com/about">External</a>
      <a href="/files/brochure.pdf">PDF</a>
      <a href="mailto:hi@example.com">Mail</a>
      <a href="/contact">Contact</a>
      <a href="/about/">About</a>
    </body></html>
    """
    links = extract_internal_links(html, "https://example.com/", "example.com")
    assert links == [
        "https://example.com/about",
        "https://example.com/contact",
        "https://example.com/blog/post-1",
    ]


def test_crawl_website_respects_robots_max_pages_and_continues_on_404():
    pages = {
        "https://example.com/robots.txt": (
            200,
            "text/plain",
            "User-agent: *\nDisallow: /private\nSitemap: https://example.com/sitemap.xml\n",
        ),
        "https://example.com/sitemap.xml": (
            200,
            "application/xml",
            "<urlset><url><loc>https://example.com/private</loc></url>"
            "<url><loc>https://example.com/locations</loc></url></urlset>",
        ),
        "https://example.com/": (
            200,
            "text/html",
            '<html><body><a href="/about">About</a><a href="/private">Private</a></body></html>',
        ),
        "https://example.com/about": (
            200,
            "text/html",
            "<html><body><h1>About Us</h1></body></html>",
        ),
        "https://example.com/contact": (404, "text/html", "Not Found"),
        "https://example.com/locations": (
            200,
            "text/html",
            "<html><body><p>New York, USA</p></body></html>",
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in pages:
            status, ctype, body = pages[url]
            return httpx.Response(
                status,
                text=body,
                headers={"content-type": ctype},
                request=request,
            )
        return httpx.Response(404, text="Not Found", headers={"content-type": "text/html"}, request=request)

    with (
        patch("app.modules.scraping.crawler.validate_safe_url", return_value=None),
        patch("app.modules.scraping.fetcher.validate_safe_url", return_value=None),
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client,
    ):
        result = crawl_website(
            "https://example.com",
            max_pages=15,
            delay_seconds=0.0,
            client=client,
        )

    crawled_urls = [p.url for p in result.pages]
    assert "https://example.com/" in crawled_urls
    assert "https://example.com/about" in crawled_urls
    assert "https://example.com/locations" in crawled_urls
    assert "https://example.com/private" not in crawled_urls
    assert "https://example.com/private" in result.skipped_by_robots
    assert any(err.url == "https://example.com/contact" for err in result.errors)
    assert result.attempted_count <= 15


def test_crawl_website_enforces_max_pages_limit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<html><body><a href="/p1">1</a><a href="/p2">2</a><a href="/p3">3</a></body></html>',
            headers={"content-type": "text/html"},
            request=request,
        )

    with (
        patch("app.modules.scraping.crawler.validate_safe_url", return_value=None),
        patch("app.modules.scraping.fetcher.validate_safe_url", return_value=None),
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client,
    ):
        result = crawl_website(
            "https://example.com",
            max_pages=3,
            delay_seconds=0.0,
            client=client,
        )

    assert result.attempted_count == 3
    assert len(result.pages) == 3
