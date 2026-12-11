"""Structured company data extraction with source URL tracking."""

from dataclasses import dataclass, field
import json
import re
from urllib.parse import urlparse, urlunparse

from bs4 import BeautifulSoup

from app.modules.scraping.parser import (
    _clean_text,
    _dedupe_preserve_order,
    extract_description,
    extract_emails,
    extract_phone_numbers,
    extract_title,
)

SOCIAL_DOMAINS: dict[str, tuple[str, ...]] = {
    "linkedin": ("linkedin.com",),
    "facebook": ("facebook.com", "fb.com"),
    "instagram": ("instagram.com",),
    "x": ("x.com", "twitter.com"),
}

SOCIAL_SHARE_PATTERNS = (
    "/sharer",
    "/share",
    "/intent/",
    "sharearticle",
    "dialog/feed",
)

INDUSTRY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Information Technology": (
        "software",
        "saas",
        "cloud",
        "ai ",
        "artificial intelligence",
        "web development",
        "mobile app",
        "cybersecurity",
        "devops",
        "it services",
    ),
    "Marketing & Advertising": (
        "marketing",
        "seo",
        "digital agency",
        "branding",
        "advertising",
        "social media agency",
    ),
    "Finance & Accounting": (
        "fintech",
        "accounting",
        "financial",
        "tax",
        "investment",
        "banking",
    ),
    "Healthcare": (
        "healthcare",
        "medical",
        "clinic",
        "telehealth",
        "biotech",
        "pharma",
    ),
    "E-Commerce & Retail": (
        "ecommerce",
        "e-commerce",
        "online store",
        "retail",
        "shopify",
    ),
    "Consulting": (
        "consulting",
        "advisory",
        "management consulting",
        "strategy",
    ),
    "Legal": ("law firm", "legal services", "attorney", "litigation"),
    "Real Estate": ("real estate", "property management", "commercial real estate"),
    "Education": ("edtech", "online courses", "training", "university", "academy"),
}


@dataclass(frozen=True)
class SourcedValue:
    """An extracted field value paired with the exact page URL where it was found."""

    value: str
    source_url: str


@dataclass(frozen=True)
class SocialLink:
    """Extracted social media profile link."""

    platform: str
    url: str
    source_url: str


@dataclass(frozen=True)
class LocationInfo:
    """Extracted company location details."""

    address: str = ""
    city: str = ""
    country: str = ""
    source_url: str = ""


@dataclass
class PageExtraction:
    """All structured business data extracted from a single crawled page."""

    source_url: str
    company_name: SourcedValue | None = None
    description: SourcedValue | None = None
    industry: SourcedValue | None = None
    emails: list[SourcedValue] = field(default_factory=list)
    phone_numbers: list[SourcedValue] = field(default_factory=list)
    social_links: list[SocialLink] = field(default_factory=list)
    location: LocationInfo | None = None


def _extract_json_ld_objects(soup: BeautifulSoup) -> list[dict[str, object]]:
    """Parse all valid JSON-LD blocks into a flat list of dicts."""
    objects: list[dict[str, object]] = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        stack = data if isinstance(data, list) else [data]
        for item in stack:
            if not isinstance(item, dict):
                continue
            if "@graph" in item and isinstance(item["@graph"], list):
                objects.extend(g for g in item["@graph"] if isinstance(g, dict))
            else:
                objects.append(item)
    return objects


def _find_org_json_ld(objects: list[dict[str, object]]) -> dict[str, object]:
    """Return the first Organization/LocalBusiness-like JSON-LD object if present."""
    org_types = {"organization", "corporation", "localbusiness", "professionalservice"}
    for obj in objects:
        raw_type = obj.get("@type", "")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(t).lower() in org_types for t in types):
            return obj
    return {}


def _clean_social_url(raw_url: str) -> str:
    """Strip tracking query parameters and trailing slashes from a social URL."""
    parsed = urlparse(raw_url.strip())
    path = parsed.path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", "", ""))


def _classify_social_url(url: str) -> str | None:
    """Return social platform key if URL is a valid profile link, else None."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    lower_url = url.lower()
    if any(pattern in lower_url for pattern in SOCIAL_SHARE_PATTERNS):
        return None
    if not parsed.path or parsed.path == "/":
        return None

    for platform, domains in SOCIAL_DOMAINS.items():
        if any(host == d or host.endswith(f".{d}") for d in domains):
            return platform
    return None


def extract_social_links(
    soup: BeautifulSoup,
    source_url: str,
    org_json_ld: dict[str, object] | None = None,
) -> list[SocialLink]:
    """Extract LinkedIn, Facebook, Instagram, and X links from anchors and JSON-LD."""
    candidates: list[str] = [str(a.get("href", "")).strip() for a in soup.select("a[href]")]

    if org_json_ld:
        same_as = org_json_ld.get("sameAs")
        if isinstance(same_as, list):
            candidates.extend(str(u) for u in same_as)
        elif isinstance(same_as, str):
            candidates.append(same_as)

    seen_urls: set[str] = set()
    results: list[SocialLink] = []
    for raw in candidates:
        platform = _classify_social_url(raw)
        if not platform:
            continue
        cleaned = _clean_social_url(raw)
        if cleaned not in seen_urls:
            seen_urls.add(cleaned)
            results.append(SocialLink(platform=platform, url=cleaned, source_url=source_url))

    return results


def extract_location(
    soup: BeautifulSoup,
    source_url: str,
    org_json_ld: dict[str, object] | None = None,
) -> LocationInfo | None:
    """Extract company address, city, and country from JSON-LD, microdata, or <address>."""
    if org_json_ld and isinstance(org_json_ld.get("address"), dict):
        addr = org_json_ld["address"]
        street = _clean_text(str(addr.get("streetAddress", "")))
        city = _clean_text(str(addr.get("addressLocality", "")))
        country_raw = addr.get("addressCountry", "")
        if isinstance(country_raw, dict):
            country = _clean_text(str(country_raw.get("name", "")))
        else:
            country = _clean_text(str(country_raw))
        if any((street, city, country)):
            return LocationInfo(
                address=street,
                city=city,
                country=country,
                source_url=source_url,
            )

    street_el = soup.find(attrs={"itemprop": "streetAddress"})
    city_el = soup.find(attrs={"itemprop": "addressLocality"})
    country_el = soup.find(attrs={"itemprop": "addressCountry"})
    if any((street_el, city_el, country_el)):
        return LocationInfo(
            address=_clean_text(street_el.get_text(" ", strip=True)) if street_el else "",
            city=_clean_text(city_el.get_text(" ", strip=True)) if city_el else "",
            country=_clean_text(country_el.get_text(" ", strip=True)) if country_el else "",
            source_url=source_url,
        )

    address_tag = soup.find("address")
    if address_tag:
        raw_addr = _clean_text(address_tag.get_text(" ", strip=True))
        if raw_addr and len(raw_addr) <= 200:
            parts = [p.strip() for p in raw_addr.split(",") if p.strip()]
            city = parts[-2] if len(parts) >= 2 else ""
            country = parts[-1] if len(parts) >= 2 else ""
            return LocationInfo(
                address=raw_addr,
                city=city,
                country=country,
                source_url=source_url,
            )

    return None


def extract_industry(
    soup: BeautifulSoup,
    description: str,
    visible_text: str,
    org_json_ld: dict[str, object] | None = None,
) -> str:
    """Best-effort industry extraction from JSON-LD, meta tags, or keyword matching."""
    if org_json_ld and org_json_ld.get("industry"):
        return _clean_text(str(org_json_ld["industry"]))

    keywords_tag = soup.find("meta", attrs={"name": "keywords"})
    keywords_text = _clean_text(str(keywords_tag.get("content", ""))) if keywords_tag else ""

    corpus = f"{description} {keywords_text} {visible_text[:2000]}".lower()
    best_industry = ""
    best_hits = 0

    for industry, terms in INDUSTRY_KEYWORDS.items():
        hits = sum(1 for term in terms if re.search(rf"\b{re.escape(term.strip())}", corpus))
        if hits > best_hits:
            best_hits = hits
            best_industry = industry

    return best_industry


def extract_page_data(html: str, source_url: str) -> PageExtraction:
    """Extract all MVP company lead fields from a single HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    json_ld_objects = _extract_json_ld_objects(soup)
    org_json_ld = _find_org_json_ld(json_ld_objects)

    # Extract social links and location before decomposing non-visible tags.
    social_links = extract_social_links(soup, source_url, org_json_ld=org_json_ld)
    location = extract_location(soup, source_url, org_json_ld=org_json_ld)

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    visible_text = soup.get_text(" ", strip=True)

    raw_name = _clean_text(str(org_json_ld.get("name", ""))) or extract_title(soup)
    company_name = SourcedValue(value=raw_name, source_url=source_url) if raw_name else None

    raw_desc = _clean_text(str(org_json_ld.get("description", ""))) or extract_description(soup)
    description = SourcedValue(value=raw_desc, source_url=source_url) if raw_desc else None

    raw_emails = extract_emails(soup, visible_text)
    if org_json_ld.get("email"):
        ld_email = _clean_text(str(org_json_ld["email"])).removeprefix("mailto:").lower()
        raw_emails = _dedupe_preserve_order([ld_email, *raw_emails])

    raw_phones = extract_phone_numbers(soup, visible_text)
    if org_json_ld.get("telephone"):
        ld_phone = _clean_text(str(org_json_ld["telephone"]))
        raw_phones = _dedupe_preserve_order([ld_phone, *raw_phones])

    industry_str = extract_industry(
        soup,
        description=raw_desc,
        visible_text=visible_text,
        org_json_ld=org_json_ld,
    )
    industry = SourcedValue(value=industry_str, source_url=source_url) if industry_str else None

    return PageExtraction(
        source_url=source_url,
        company_name=company_name,
        description=description,
        industry=industry,
        emails=[SourcedValue(value=e, source_url=source_url) for e in raw_emails],
        phone_numbers=[SourcedValue(value=p, source_url=source_url) for p in raw_phones],
        social_links=social_links,
        location=location,
    )
