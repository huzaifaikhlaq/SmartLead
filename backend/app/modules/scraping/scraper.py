"""Main Phase 1 scraper orchestration and CLI entry point."""

import argparse
import json

from app.modules.scraping.fetcher import fetch_page
from app.modules.scraping.parser import parse_business_info


def scrape_url(url: str, timeout: int = 10) -> dict[str, object]:
    """Fetch a website URL and return structured business lead information."""
    fetch_result = fetch_page(url, timeout=timeout)

    if fetch_result.error or fetch_result.html is None:
        return {
            "website": fetch_result.domain,
            "title": "",
            "emails": [],
            "phone_numbers": [],
            "description": "",
            "status": "failed",
            "error": fetch_result.error or "Empty response body.",
        }

    parsed = parse_business_info(fetch_result.html)
    return {
        "website": fetch_result.domain,
        "title": parsed["title"],
        "emails": parsed["emails"],
        "phone_numbers": parsed["phone_numbers"],
        "description": parsed["description"],
        "status": "completed",
    }


def main() -> None:
    """Run the scraper from the command line."""
    arg_parser = argparse.ArgumentParser(
        description="SmartLead Phase 1 URL scraper"
    )
    arg_parser.add_argument("url", help="Website URL to scrape")
    arg_parser.add_argument(
        "--timeout",
        type=int,
        default=10,
        help="HTTP request timeout in seconds (default: 10)",
    )
    args = arg_parser.parse_args()

    result = scrape_url(args.url, timeout=args.timeout)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
