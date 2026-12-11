"""End-to-end scraping service: crawl -> extract -> clean."""

import argparse
import json

import httpx

from app.modules.scraping.cleaner import clean_company_lead
from app.modules.scraping.crawler import crawl_website
from app.modules.scraping.extractor import extract_page_data
from app.modules.scraping.fetcher import UnsafeURLError


def scrape_company_website(
    url: str,
    max_pages: int = 15,
    timeout: int = 10,
    delay_seconds: float = 0.5,
    client: httpx.Client | None = None,
) -> dict[str, object]:
    """Crawl a company website, extract lead info, and return cleaned structured data."""
    try:
        crawl_result = crawl_website(
            url,
            max_pages=max_pages,
            timeout=timeout,
            delay_seconds=delay_seconds,
            client=client,
        )
    except (ValueError, UnsafeURLError) as exc:
        return {
            "status": "failed",
            "error": str(exc),
            "company": None,
            "crawl_summary": {
                "pages_attempted": 0,
                "pages_succeeded": 0,
                "pages_failed": 0,
                "skipped_by_robots": [],
                "errors": [],
            },
        }

    extractions = [
        extract_page_data(page.html, source_url=page.url)
        for page in crawl_result.pages
    ]
    cleaned_lead = clean_company_lead(extractions, domain=crawl_result.domain)

    status = "completed" if crawl_result.pages else "failed"
    return {
        "status": status,
        "company": cleaned_lead.to_dict(),
        "crawl_summary": {
            "pages_attempted": crawl_result.attempted_count,
            "pages_succeeded": len(crawl_result.pages),
            "pages_failed": len(crawl_result.errors),
            "skipped_by_robots": crawl_result.skipped_by_robots,
            "errors": [
                {"url": err.url, "error": err.error}
                for err in crawl_result.errors
            ],
        },
    }


def main() -> None:
    """CLI entry point for the full SmartLead company scraper."""
    arg_parser = argparse.ArgumentParser(
        description="SmartLead Company Website Lead Scraper"
    )
    arg_parser.add_argument("url", help="Company website URL to scrape")
    arg_parser.add_argument(
        "--max-pages",
        type=int,
        default=15,
        help="Maximum internal pages to crawl (default: 15)",
    )
    arg_parser.add_argument(
        "--timeout",
        type=int,
        default=10,
        help="HTTP request timeout in seconds (default: 10)",
    )
    arg_parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="Delay in seconds between requests (default: 0.5)",
    )
    args = arg_parser.parse_args()

    result = scrape_company_website(
        args.url,
        max_pages=args.max_pages,
        timeout=args.timeout,
        delay_seconds=args.delay,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
