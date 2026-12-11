"""HTTP fetching and URL normalization utilities for SmartLead."""

from dataclasses import dataclass
from urllib.parse import urlparse

import requests

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


@dataclass(frozen=True)
class FetchResult:
    """Result of fetching a web page."""

    url: str
    domain: str
    status_code: int | None = None
    html: str | None = None
    error: str | None = None


def normalize_url(raw_url: str) -> str:
    """Validate and normalize a user-supplied URL to an HTTP(S) URL."""
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")

    if "://" not in cleaned:
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")
    if not parsed.netloc or "." not in parsed.netloc.split(":")[0]:
        raise ValueError(f"Invalid URL host: {raw_url}")

    return cleaned


def extract_domain(url: str) -> str:
    """Extract a clean lowercase domain name from a URL."""
    parsed = urlparse(url)
    host = parsed.netloc.split(":")[0].lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def fetch_page(url: str, timeout: int = 10) -> FetchResult:
    """Fetch HTML content from a URL with safe error handling."""
    try:
        normalized = normalize_url(url)
    except ValueError as exc:
        return FetchResult(url=url, domain="", error=str(exc))

    domain = extract_domain(normalized)

    try:
        response = requests.get(
            normalized,
            headers=DEFAULT_HEADERS,
            timeout=timeout,
            allow_redirects=True,
        )
        response.raise_for_status()
        final_domain = extract_domain(response.url) or domain
        return FetchResult(
            url=response.url,
            domain=final_domain,
            status_code=response.status_code,
            html=response.text,
        )
    except requests.exceptions.Timeout:
        return FetchResult(
            url=normalized,
            domain=domain,
            error=f"Request timed out after {timeout}s.",
        )
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        return FetchResult(
            url=normalized,
            domain=domain,
            status_code=status,
            error=f"HTTP error {status}: {exc}",
        )
    except requests.exceptions.RequestException as exc:
        return FetchResult(
            url=normalized,
            domain=domain,
            error=f"Request failed: {exc}",
        )
