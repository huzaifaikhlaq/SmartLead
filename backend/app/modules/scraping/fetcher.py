"""HTTPX fetching, URL normalization, and SSRF protection for SmartLead."""

from dataclasses import dataclass
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain"}
BLOCKED_SUFFIXES = (".local", ".internal", ".localhost")
MAX_REDIRECTS = 5


class UnsafeURLError(ValueError):
    """Raised when a URL fails validation or SSRF safety checks."""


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
    if not parsed.hostname:
        raise ValueError(f"Invalid URL host: {raw_url}")

    return cleaned


def extract_domain(url: str) -> str:
    """Extract a clean lowercase domain name from a URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _is_public_ip(ip_str: str) -> bool:
    """Return True only if the IP address is globally routable."""
    ip = ipaddress.ip_address(ip_str)
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_safe_url(url: str) -> None:
    """Block localhost, private/internal IPs, and invalid hosts (SSRF guard)."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeURLError(f"Unsupported URL scheme: {parsed.scheme}")

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise UnsafeURLError("Missing hostname.")

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(BLOCKED_SUFFIXES):
        raise UnsafeURLError(f"Blocked internal hostname: {hostname}")

    # Direct IP literal check before DNS resolution.
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not _is_public_ip(hostname):
            raise UnsafeURLError(f"Blocked non-public IP address: {hostname}")
        return

    if "." not in hostname:
        raise UnsafeURLError(f"Invalid public domain: {hostname}")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve host '{hostname}': {exc}") from exc

    resolved_ips = {entry[4][0] for entry in addr_info if entry[4]}
    if not resolved_ips:
        raise UnsafeURLError(f"No IP addresses resolved for '{hostname}'.")

    for ip_str in resolved_ips:
        if not _is_public_ip(ip_str):
            raise UnsafeURLError(
                f"Blocked host '{hostname}' resolving to non-public IP {ip_str}."
            )


def fetch_page(
    url: str,
    timeout: int = 10,
    client: httpx.Client | None = None,
) -> FetchResult:
    """Fetch HTML content with HTTPX, enforcing SSRF checks on every redirect hop."""
    try:
        current_url = normalize_url(url)
    except ValueError as exc:
        return FetchResult(url=url, domain="", error=str(exc))

    domain = extract_domain(current_url)
    owns_client = client is None
    active_client = client or httpx.Client(
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        follow_redirects=False,
    )

    try:
        for _ in range(MAX_REDIRECTS + 1):
            try:
                validate_safe_url(current_url)
            except UnsafeURLError as exc:
                return FetchResult(url=current_url, domain=domain, error=str(exc))

            response = active_client.get(current_url)

            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    return FetchResult(
                        url=current_url,
                        domain=domain,
                        status_code=response.status_code,
                        error="Redirect response missing Location header.",
                    )
                current_url = urljoin(current_url, location)
                continue

            response.raise_for_status()
            final_domain = extract_domain(str(response.url)) or domain

            content_type = response.headers.get("content-type", "").lower()
            if content_type and not (
                "text/html" in content_type
                or "application/xhtml+xml" in content_type
                or "text/plain" in content_type
            ):
                return FetchResult(
                    url=str(response.url),
                    domain=final_domain,
                    status_code=response.status_code,
                    error=f"Unsupported content type: {content_type}",
                )

            return FetchResult(
                url=str(response.url),
                domain=final_domain,
                status_code=response.status_code,
                html=response.text,
            )

        return FetchResult(
            url=current_url,
            domain=domain,
            error=f"Exceeded maximum redirects ({MAX_REDIRECTS}).",
        )
    except httpx.TimeoutException:
        return FetchResult(
            url=current_url,
            domain=domain,
            error=f"Request timed out after {timeout}s.",
        )
    except httpx.HTTPStatusError as exc:
        return FetchResult(
            url=current_url,
            domain=domain,
            status_code=exc.response.status_code,
            error=f"HTTP error {exc.response.status_code}: {exc}",
        )
    except httpx.HTTPError as exc:
        return FetchResult(
            url=current_url,
            domain=domain,
            error=f"Request failed: {exc}",
        )
    finally:
        if owns_client:
            active_client.close()
