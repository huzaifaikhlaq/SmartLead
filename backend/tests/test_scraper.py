"""Unit tests for Phase 1 scraping foundation."""

from unittest.mock import Mock, patch

import pytest
import requests

from app.modules.scraping.fetcher import extract_domain, normalize_url
from app.modules.scraping.parser import parse_business_info
from app.modules.scraping.scraper import scrape_url


def test_normalize_url_adds_https_when_missing():
    assert normalize_url("example.com") == "https://example.com"
    assert normalize_url("  http://example.com/about ") == "http://example.com/about"


@pytest.mark.parametrize("bad_url", ["", "   ", "ftp://example.com", "not-a-domain"])
def test_normalize_url_rejects_invalid_inputs(bad_url: str):
    with pytest.raises(ValueError):
        normalize_url(bad_url)


def test_extract_domain_strips_www_and_port():
    assert extract_domain("https://www.Example.com:8443/contact") == "example.com"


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
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.url = "https://www.example.com/"
    mock_response.text = (
        "<html><head><title>Example Company</title>"
        '<meta name="description" content="Business description"></head>'
        "<body><p>Email info@example.com</p></body></html>"
    )
    mock_response.raise_for_status.return_value = None

    with patch("app.modules.scraping.fetcher.requests.get", return_value=mock_response):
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
    with patch(
        "app.modules.scraping.fetcher.requests.get",
        side_effect=requests.exceptions.Timeout("timed out"),
    ):
        result = scrape_url("https://example.com", timeout=5)

    assert result["website"] == "example.com"
    assert result["status"] == "failed"
    assert result["emails"] == []
    assert result["phone_numbers"] == []
    assert "timed out" in str(result["error"]).lower()
