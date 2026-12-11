"""Website crawler for SmartLead (same-domain, priority paths, sitemap & robots.txt)."""

from collections import deque
from dataclasses import dataclass, field
import time
from urllib.parse import urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET

import httpx
from bs4 import BeautifulSoup

from app.modules.scraping.fetcher import (
    DEFAULT_HEADERS,
    extract_domain,
    fetch_page,
    normalize_url,
    validate_safe_url,
    UnsafeURLError,
)

PRIORITY_1_PATHS = ("/about", "/contact")
PRIORITY_2_PATHS = (
    "/contact-us",
    "/team",
    "/our-team",
    "/company",
    "/services",
    "/locations",
    "/imprint",
)
HIGH_VALUE_KEYWORDS = (
    "contact",
    "about",
    "team",
    "company",
    "service",
    "location",
    "imprint",
)
SKIP_EXTENSIONS = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".css",
    ".js",
    ".json",
    ".xml",
    ".zip",
    ".mp4",
    ".mp3",
    ".woff",
    ".woff2",
    ".ttf",
)


@dataclass(frozen=True)
class CrawledPage:
    """Successfully fetched HTML page with its canonical source URL."""

    url: str
    status_code: int
    html: str


@dataclass(frozen=True)
class CrawlError:
    """Recorded error for a page that failed or was skipped during crawling."""

    url: str
    error: str


@dataclass
class CrawlResult:
    """Aggregated output of crawling a company website."""

    root_url: str
    domain: str
    pages: list[CrawledPage] = field(default_factory=list)
    errors: list[CrawlError] = field(default_factory=list)
    skipped_by_robots: list[str] = field(default_factory=list)
    attempted_count: int = 0


def canonicalize_url(url: str) -> str:
    """Normalize a URL for deduplication (strip fragments and trailing non-root slashes)."""
    parsed = urlparse(url.strip())
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, ""))


def _is_crawlable_internal_url(url: str, target_domain: str) -> bool:
    """Return True if URL belongs to target_domain and points to a likely HTML page."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    if extract_domain(url) != target_domain:
        return False
    lower_path = (parsed.path or "").lower()
    return not lower_path.endswith(SKIP_EXTENSIONS)


def _link_priority_score(url: str) -> int:
    """Lower score = higher crawl priority."""
    path = urlparse(url).path.lower()
    if path == "/":
        return 0
    for idx, p1 in enumerate(PRIORITY_1_PATHS):
        if path == p1:
            return 1 + idx
    for idx, p2 in enumerate(PRIORITY_2_PATHS):
        if path == p2:
            return 10 + idx
    if any(kw in path for kw in HIGH_VALUE_KEYWORDS):
        return 30
    return 50


def _load_robots_and_sitemaps(
    base_origin: str,
    client: httpx.Client,
) -> tuple[RobotFileParser | None, list[str]]:
    """Fetch and parse /robots.txt if available, returning (parser, sitemap_urls)."""
    robots_url = f"{base_origin}/robots.txt"
    try:
        validate_safe_url(robots_url)
        resp = client.get(robots_url)
    except (UnsafeURLError, httpx.HTTPError):
        return None, [f"{base_origin}/sitemap.xml"]

    if resp.status_code != 200 or not resp.text:
        return None, [f"{base_origin}/sitemap.xml"]

    lines = resp.text.splitlines()
    parser = RobotFileParser()
    parser.parse(lines)

    sitemaps: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith("sitemap:"):
            sitemap_url = stripped.split(":", 1)[1].strip()
            if sitemap_url:
                sitemaps.append(sitemap_url)

    if not sitemaps:
        sitemaps.append(f"{base_origin}/sitemap.xml")

    return parser, sitemaps


def _discover_sitemap_urls(
    sitemap_urls: list[str],
    target_domain: str,
    client: httpx.Client,
    limit: int = 30,
) -> list[str]:
    """Fetch XML sitemaps and return up to `limit` internal candidate URLs."""
    discovered: list[str] = []
    seen: set[str] = set()

    for sitemap_url in sitemap_urls[:3]:
        if len(discovered) >= limit:
            break
        try:
            validate_safe_url(sitemap_url)
            resp = client.get(sitemap_url)
            if resp.status_code != 200 or not resp.text:
                continue
            root = ET.fromstring(resp.text)
        except (UnsafeURLError, httpx.HTTPError, ET.ParseError):
            continue

        for loc in root.iter():
            if loc.tag.endswith("loc") and loc.text:
                candidate = canonicalize_url(loc.text.strip())
                if candidate not in seen and _is_crawlable_internal_url(candidate, target_domain):
                    seen.add(candidate)
                    discovered.append(candidate)
                    if len(discovered) >= limit:
                        break

    discovered.sort(key=_link_priority_score)
    return discovered


def extract_internal_links(html: str, page_url: str, target_domain: str) -> list[str]:
    """Extract and prioritize same-domain links from an HTML page."""
    soup = BeautifulSoup(html, "html.parser")
    links: list[str] = []
    seen: set[str] = set()

    for anchor in soup.select("a[href]"):
        raw_href = str(anchor.get("href", "")).strip()
        if not raw_href or raw_href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = canonicalize_url(urljoin(page_url, raw_href))
        if absolute not in seen and _is_crawlable_internal_url(absolute, target_domain):
            seen.add(absolute)
            links.append(absolute)

    links.sort(key=_link_priority_score)
    return links


def crawl_website(
    url: str,
    max_pages: int = 15,
    timeout: int = 10,
    delay_seconds: float = 0.5,
    client: httpx.Client | None = None,
) -> CrawlResult:
    """Crawl a company website up to `max_pages`, prioritizing key business pages."""
    if max_pages < 1:
        raise ValueError("max_pages must be at least 1.")

    normalized = normalize_url(url)
    domain = extract_domain(normalized)
    parsed_root = urlparse(normalized)
    base_origin = f"{parsed_root.scheme}://{parsed_root.netloc}"
    root_canonical = canonicalize_url(normalized)

    result = CrawlResult(root_url=root_canonical, domain=domain)
    owns_client = client is None
    active_client = client or httpx.Client(
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        follow_redirects=False,
    )

    try:
        robots_parser, sitemap_urls = _load_robots_and_sitemaps(base_origin, active_client)
        user_agent = DEFAULT_HEADERS["User-Agent"]

        # Seed queue: homepage first, then Priority 1 & Priority 2 candidate paths.
        seed_urls: list[str] = [root_canonical]
        for path in (*PRIORITY_1_PATHS, *PRIORITY_2_PATHS):
            seed_urls.append(canonicalize_url(f"{base_origin}{path}"))

        # Add sitemap candidates after priority paths.
        seed_urls.extend(_discover_sitemap_urls(sitemap_urls, domain, active_client))

        queue: deque[str] = deque()
        queued_or_visited: set[str] = set()

        def enqueue(candidate_url: str) -> None:
            canon = canonicalize_url(candidate_url)
            if canon not in queued_or_visited and _is_crawlable_internal_url(canon, domain):
                queued_or_visited.add(canon)
                queue.append(canon)

        for seed in seed_urls:
            enqueue(seed)

        while queue and result.attempted_count < max_pages:
            target_url = queue.popleft()

            if robots_parser and not robots_parser.can_fetch(user_agent, target_url):
                result.skipped_by_robots.append(target_url)
                continue

            if result.attempted_count > 0 and delay_seconds > 0:
                time.sleep(delay_seconds)

            result.attempted_count += 1
            fetch_res = fetch_page(target_url, timeout=timeout, client=active_client)

            if fetch_res.error or fetch_res.html is None:
                result.errors.append(
                    CrawlError(url=target_url, error=fetch_res.error or "Empty HTML.")
                )
                continue

            final_canonical = canonicalize_url(fetch_res.url)
            queued_or_visited.add(final_canonical)

            if extract_domain(final_canonical) != domain:
                result.errors.append(
                    CrawlError(
                        url=target_url,
                        error=f"Redirected outside target domain to {final_canonical}",
                    )
                )
                continue

            result.pages.append(
                CrawledPage(
                    url=final_canonical,
                    status_code=fetch_res.status_code or 200,
                    html=fetch_res.html,
                )
            )

            # Discover additional internal links from the fetched page.
            for link in extract_internal_links(fetch_res.html, final_canonical, domain):
                enqueue(link)

        return result
    finally:
        if owns_client:
            active_client.close()
