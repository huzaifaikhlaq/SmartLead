"""Unit tests for Phase 3 structured data extraction."""

from app.modules.scraping.extractor import extract_page_data


def test_extract_page_data_reads_json_ld_and_preserves_source_url():
    html = """
    <html>
      <head>
        <title>ABC Technologies | Home</title>
        <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@type": "Organization",
          "name": "ABC Technologies",
          "description": "Enterprise software development company.",
          "industry": "Information Technology",
          "email": "info@abctech.com",
          "telephone": "+1 234 567 890",
          "sameAs": [
            "https://www.linkedin.com/company/abc-tech?trk=nav",
            "https://x.com/abctech"
          ],
          "address": {
            "@type": "PostalAddress",
            "streetAddress": "350 Fifth Ave",
            "addressLocality": "New York",
            "addressCountry": "USA"
          }
        }
        </script>
      </head>
      <body>
        <a href="mailto:sales@abctech.com">Sales</a>
        <a href="https://www.facebook.com/sharer/sharer.php?u=https://abctech.com">Share</a>
        <a href="https://www.instagram.com/abctech/?utm_source=web">Instagram</a>
      </body>
    </html>
    """
    source = "https://abctech.com/contact"
    data = extract_page_data(html, source_url=source)

    assert data.company_name is not None
    assert data.company_name.value == "ABC Technologies"
    assert data.company_name.source_url == source

    assert data.description is not None
    assert data.description.value == "Enterprise software development company."

    assert data.industry is not None
    assert data.industry.value == "Information Technology"

    assert [e.value for e in data.emails] == ["info@abctech.com", "sales@abctech.com"]
    assert all(e.source_url == source for e in data.emails)

    assert [p.value for p in data.phone_numbers] == ["+1 234 567 890"]

    social_map = {s.platform: s.url for s in data.social_links}
    assert social_map == {
        "linkedin": "https://www.linkedin.com/company/abc-tech",
        "x": "https://x.com/abctech",
        "instagram": "https://www.instagram.com/abctech",
    }
    assert "facebook" not in social_map

    assert data.location is not None
    assert data.location.address == "350 Fifth Ave"
    assert data.location.city == "New York"
    assert data.location.country == "USA"
    assert data.location.source_url == source


def test_extract_page_data_fallback_address_and_industry_keywords():
    html = """
    <html>
      <head>
        <title>GrowthSpark Agency</title>
        <meta name="description" content="A digital agency focused on SEO and branding." />
      </head>
      <body>
        <address>42 Market Street, San Francisco, USA</address>
        <p>We provide marketing and advertising campaigns for startups.</p>
      </body>
    </html>
    """
    data = extract_page_data(html, source_url="https://growthspark.io/about")

    assert data.industry is not None
    assert data.industry.value == "Marketing & Advertising"
    assert data.location is not None
    assert data.location.city == "San Francisco"
    assert data.location.country == "USA"
