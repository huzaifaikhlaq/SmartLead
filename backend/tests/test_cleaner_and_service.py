"""Unit tests for Phase 4 data cleaner and end-to-end scraping service."""

from unittest.mock import patch

import httpx

from app.modules.scraping.cleaner import clean_company_lead, clean_company_name
from app.modules.scraping.extractor import (
    LocationInfo,
    PageExtraction,
    SocialLink,
    SourcedValue,
)
from app.modules.scraping.service import scrape_company_website


def test_clean_company_name_strips_title_suffixes():
    assert clean_company_name("ABC Technologies | Home") == "ABC Technologies"
    assert clean_company_name("Acme Corp - Contact Us") == "Acme Corp"


def test_clean_company_lead_deduplicates_across_pages_and_picks_best_location():
    home_ext = PageExtraction(
        source_url="https://abctech.com/",
        company_name=SourcedValue("ABC Technologies | Home", "https://abctech.com/"),
        description=SourcedValue("Software company.", "https://abctech.com/"),
        emails=[
            SourcedValue("INFO@abctech.com", "https://abctech.com/"),
            SourcedValue("test@test.com", "https://abctech.com/"),
        ],
        phone_numbers=[SourcedValue("+1 (234) 567-8900", "https://abctech.com/")],
        social_links=[
            SocialLink("linkedin", "https://linkedin.com/company/abc", "https://abctech.com/")
        ],
    )
    contact_ext = PageExtraction(
        source_url="https://abctech.com/contact",
        emails=[
            SourcedValue("info@abctech.com", "https://abctech.com/contact"),
            SourcedValue("sales@abctech.com", "https://abctech.com/contact"),
        ],
        phone_numbers=[SourcedValue("+1 234-567-8900", "https://abctech.com/contact")],
        location=LocationInfo(
            address="350 Fifth Ave",
            city="New York",
            country="USA",
            source_url="https://abctech.com/contact",
        ),
        social_links=[
            SocialLink("linkedin", "https://linkedin.com/company/abc", "https://abctech.com/contact"),
            SocialLink("x", "https://x.com/abctech", "https://abctech.com/contact"),
        ],
    )

    cleaned = clean_company_lead([home_ext, contact_ext], domain="abctech.com")

    assert cleaned.company_name == SourcedValue("ABC Technologies", "https://abctech.com/")
    assert [e.value for e in cleaned.emails] == ["info@abctech.com", "sales@abctech.com"]
    assert all(e.validation_status == "valid_format" for e in cleaned.emails)
    assert cleaned.emails[0].source_url == "https://abctech.com/"
    assert cleaned.emails[1].source_url == "https://abctech.com/contact"

    # Equivalent phone number on /contact is deduplicated by digits.
    assert len(cleaned.phone_numbers) == 1
    assert cleaned.phone_numbers[0].value == "+1 (234) 567-8900"
    assert cleaned.phone_numbers[0].validation_status == "valid_format"

    assert len(cleaned.social_links) == 2
    assert cleaned.location is not None
    assert cleaned.location.city == "New York"
    assert cleaned.location.source_url == "https://abctech.com/contact"


def test_scrape_company_website_end_to_end():
    pages = {
        "https://abctech.com/": (
            200,
            "<html><head><title>ABC Technologies | Home</title>"
            '<meta name="description" content="Custom software development company.">'
            '</head><body><a href="/about">About</a><a href="/contact">Contact</a></body></html>',
        ),
        "https://abctech.com/about": (
            200,
            "<html><head><title>About ABC</title></head>"
            "<body><p>We build cloud software and SaaS products.</p></body></html>",
        ),
        "https://abctech.com/contact": (
            200,
            "<html><body>"
            '<a href="mailto:info@abctech.com">Email</a>'
            '<a href="tel:+1 234 567 8900">Call</a>'
            '<a href="https://linkedin.com/company/abc-tech">LinkedIn</a>'
            "<address>100 Main St, New York, USA</address>"
            "</body></html>",
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in pages:
            status, body = pages[url]
            return httpx.Response(status, text=body, headers={"content-type": "text/html"}, request=request)
        return httpx.Response(404, text="Not found", headers={"content-type": "text/html"}, request=request)

    with (
        patch("app.modules.scraping.crawler.validate_safe_url", return_value=None),
        patch("app.modules.scraping.fetcher.validate_safe_url", return_value=None),
        httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client,
    ):
        result = scrape_company_website(
            "https://abctech.com",
            max_pages=5,
            delay_seconds=0.0,
            client=client,
        )

    assert result["status"] == "completed"
    company = result["company"]
    assert isinstance(company, dict)
    assert company["website"] == "abctech.com"
    assert company["company_name"]["value"] == "ABC Technologies"
    assert company["emails"][0]["value"] == "info@abctech.com"
    assert company["emails"][0]["source_url"] == "https://abctech.com/contact"
    assert company["location"]["city"] == "New York"
    assert result["crawl_summary"]["pages_succeeded"] == 3
