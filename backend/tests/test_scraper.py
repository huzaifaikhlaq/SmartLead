"""Unit tests for Phase 1 HTTPX fetcher, SSRF guard, and HTML parser."""

import socket
from unittest.mock import patch

import httpx
import pytest

from app.modules.scraping.fetcher import (
    UnsafeURLError,
    extract_domain,
    fetch_page,
    normalize_url,
    validate_safe_url,
)
from app.modules.scraping.parser import parse_business_info
from app.modules.scraping.scraper import scrape_url


def test_normalize_url_adds_https_when_missing():
    assert normalize_url("example.com") == "https://example.com"
    assert normalize_url("  http://example.com/about ") == "http://example.com/about"


@pytest.mark.parametrize("bad_url", ["", "   ", "ftp://example.com"])
def test_normalize_url_rejects_invalid_inputs(bad_url: str):
    with pytest.raises(ValueError):
        normalize_url(bad_url)


def test_extract_domain_strips_www_and_port():
    assert extract_domain("https://www.Example.com:8443/contact") == "example.com"


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://localhost/admin",
        "http://127.0.0.1:8000",
        "http://10.0.0.1/internal",
        "http://192.168.1.1",
        "http://169.254.169.254/latest/meta-data/",
        "https://service.internal/health",
        "https://printer.local",
        "https://intranet",
    ],
)
def test_validate_safe_url_blocks_ssrf_targets(unsafe_url: str):
    with pytest.raises(UnsafeURLError):
        validate_safe_url(unsafe_url)


def test_validate_safe_url_blocks_dns_resolving_to_private_ip():
    fake_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    with patch("app.modules.scraping.fetcher.socket.getaddrinfo", return_value=fake_addr):
        with pytest.raises(UnsafeURLError):
            validate_safe_url("https://rebind.example.com")


def test_fetch_page_blocks_unsafe_redirect_target():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1/secret"},
            request=request,
        )

    transport = httpx.MockTransport(handler)
    with (
        patch("app.modules.scraping.fetcher.validate_safe_url", side_effect=[None, UnsafeURLError("Blocked non-public IP address: 127.0.0.1")]),
        httpx.Client(transport=transport, follow_redirects=False) as client,
    ):
        result = fetch_page("https://example.com", client=client)

    assert result.html is None
    assert result.error is not None
    assert "127.0.0.1" in result.error


def test_parse_business_info_extracts_and_deduplicates():
    html = """
    <html>
      <head>
        <title>Acme Studio | Home</title>
        <meta name="description" content="We build automation tools for agencies." />
        <script>const hidden = "secret@acme.com";</script>
      </head>
      <body>
        <h1>Acme Studio</h1>
        <p>Contact us at <a href="mailto:Hello@Acme.com?subject=Hi">hello@acme.com</a>
        or sales@acme.com. Logo: hero@2x.png</p>
        <p>Call <a href="tel:+1 (555) 234-5678">+1 (555) 234-5678</a> or 555-987-6543.</p>
      </body>
    </html>
    """
    result = parse_business_info(html)

    assert result["title"] == "Acme Studio | Home"
    assert result["description"] == "We build automation tools for agencies."
    assert result["emails"] == ["hello@acme.com", "sales@acme.com"]
    assert result["phone_numbers"] == ["+1 (555) 234-5678", "555-987-6543"]


def test_parse_business_info_falls_back_to_paragraph_description():
    html = """
    <html>
      <head><title>Beta Corp</title></head>
      <body>
        <p>Short</p>
        <p>Beta Corp helps mid-market teams automate lead generation workflows.</p>
      </body>
    </html>
    """
    result = parse_business_info(html)
    assert result["description"] == (
        "Beta Corp helps mid-market teams automate lead generation workflows."
    )


def test_scrape_url_returns_completed_payload():
    html = (
        "<html><head><title>Example Company</title>"
        '<meta name="description" content="Business description"></head>'
        "<body><p>Email info@example.com</p></body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=html,
            headers={"content-type": "text/html; charset=utf-8"},
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)

    with (
        patch("app.modules.scraping.fetcher.validate_safe_url", return_value=None),
        patch("app.modules.scraping.fetcher.httpx.Client", return_value=client),
    ):
        result = scrape_url("example.com")

    assert result == {
        "website": "example.com",
        "title": "Example Company",
        "emails": ["info@example.com"],
        "phone_numbers": [],
        "description": "Business description",
        "status": "completed",
    }


def test_scrape_url_handles_request_failure():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)

    with (
        patch("app.modules.scraping.fetcher.validate_safe_url", return_value=None),
        patch("app.modules.scraping.fetcher.httpx.Client", return_value=client),
    ):
        result = scrape_url("https://example.com", timeout=5)

    assert result["website"] == "example.com"
    assert result["status"] == "failed"
    assert result["emails"] == []
    assert result["phone_numbers"] == []
    assert "timed out" in str(result["error"]).lower()
