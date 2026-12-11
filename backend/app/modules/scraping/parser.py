"""HTML parsing and business contact extraction utilities."""

import re
from collections.abc import Iterable

from bs4 import BeautifulSoup

EMAIL_REGEX = re.compile(
    r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b"
)
PHONE_REGEX = re.compile(
    r"(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]?\d{3,4}[\s.-]?\d{3,4}\b"
)
IGNORED_EMAIL_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")


def _clean_text(text: str | None) -> str:
    """Collapse internal whitespace and strip leading/trailing spaces."""
    if not text:
        return ""
    return " ".join(text.split())


def _dedupe_preserve_order(items: Iterable[str]) -> list[str]:
    """Return unique non-empty items while preserving first-seen order."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _is_valid_email(email: str) -> bool:
    """Filter out common false-positive matches such as image asset names."""
    lowered = email.lower()
    return not lowered.endswith(IGNORED_EMAIL_EXTENSIONS)


def _is_valid_phone(phone: str) -> bool:
    """Ensure extracted phone candidates contain a realistic digit count."""
    digits = re.sub(r"\D", "", phone)
    return 7 <= len(digits) <= 15


def extract_title(soup: BeautifulSoup) -> str:
    """Extract the business or page title from meta tags, title, or h1."""
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    if og_site and og_site.get("content"):
        cleaned = _clean_text(str(og_site["content"]))
        if cleaned:
            return cleaned

    if soup.title and soup.title.string:
        cleaned = _clean_text(soup.title.string)
        if cleaned:
            return cleaned

    h1 = soup.find("h1")
    if h1:
        return _clean_text(h1.get_text(" ", strip=True))

    return ""


def extract_description(soup: BeautifulSoup) -> str:
    """Extract the business description from meta tags or first paragraph."""
    for attrs in ({"name": "description"}, {"property": "og:description"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            cleaned = _clean_text(str(tag["content"]))
            if cleaned:
                return cleaned

    for paragraph in soup.find_all("p"):
        cleaned = _clean_text(paragraph.get_text(" ", strip=True))
        if len(cleaned) >= 25:
            return cleaned

    return ""


def extract_emails(soup: BeautifulSoup, visible_text: str) -> list[str]:
    """Extract and deduplicate email addresses from mailto links and text."""
    candidates: list[str] = []

    for link in soup.select('a[href^="mailto:"]'):
        href = str(link.get("href", ""))
        address = href[len("mailto:") :].split("?")[0].strip().lower()
        if address and EMAIL_REGEX.fullmatch(address) and _is_valid_email(address):
            candidates.append(address)

    for match in EMAIL_REGEX.findall(visible_text):
        lowered = match.lower()
        if _is_valid_email(lowered):
            candidates.append(lowered)

    return _dedupe_preserve_order(candidates)


def extract_phone_numbers(soup: BeautifulSoup, visible_text: str) -> list[str]:
    """Extract and deduplicate phone numbers from tel links and text."""
    candidates: list[str] = []

    for link in soup.select('a[href^="tel:"]'):
        href = str(link.get("href", ""))
        phone = _clean_text(href[len("tel:") :])
        if _is_valid_phone(phone):
            candidates.append(phone)

    for match in PHONE_REGEX.findall(visible_text):
        phone = _clean_text(match)
        if _is_valid_phone(phone):
            candidates.append(phone)

    return _dedupe_preserve_order(candidates)


def parse_business_info(html: str) -> dict[str, object]:
    """Parse structured business information from raw HTML."""
    soup = BeautifulSoup(html, "html.parser")

    # Strip non-visible tags before extracting text-based contacts and fallback copy.
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    visible_text = soup.get_text(" ", strip=True)

    return {
        "title": extract_title(soup),
        "emails": extract_emails(soup, visible_text),
        "phone_numbers": extract_phone_numbers(soup, visible_text),
        "description": extract_description(soup),
    }
