"""Data normalization, deduplication, and format validation for SmartLead."""

from dataclasses import asdict, dataclass, field
import re

from app.modules.scraping.extractor import (
    LocationInfo,
    PageExtraction,
    SocialLink,
    SourcedValue,
)

STRICT_EMAIL_REGEX = re.compile(
    r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
)
TITLE_SPLIT_REGEX = re.compile(r"\s+[|\-–—:]\s+")
PLACEHOLDER_DOMAINS = {"example.com", "test.com", "domain.com", "email.com"}


@dataclass(frozen=True)
class CleanedContact:
    """Normalized contact value with format validation status and source URL."""

    value: str
    source_url: str
    validation_status: str  # "valid_format" | "unverified"


@dataclass
class CleanedCompanyLead:
    """Consolidated, deduplicated company lead profile across crawled pages."""

    company_name: SourcedValue | None = None
    website: str = ""
    description: SourcedValue | None = None
    industry: SourcedValue | None = None
    location: LocationInfo | None = None
    emails: list[CleanedContact] = field(default_factory=list)
    phone_numbers: list[CleanedContact] = field(default_factory=list)
    social_links: list[SocialLink] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        """Serialize the cleaned lead to a JSON-friendly dictionary."""
        return {
            "company_name": asdict(self.company_name) if self.company_name else None,
            "website": self.website,
            "description": asdict(self.description) if self.description else None,
            "industry": asdict(self.industry) if self.industry else None,
            "location": asdict(self.location) if self.location else None,
            "emails": [asdict(e) for e in self.emails],
            "phone_numbers": [asdict(p) for p in self.phone_numbers],
            "social_links": [asdict(s) for s in self.social_links],
        }


def clean_company_name(raw_name: str) -> str:
    """Strip common page-title separators (e.g. 'Acme | Home') from company names."""
    cleaned = " ".join(raw_name.split())
    if not cleaned:
        return ""
    parts = TITLE_SPLIT_REGEX.split(cleaned)
    return parts[0].strip() if parts else cleaned


def normalize_email(raw_email: str) -> str:
    """Normalize email whitespace and casing."""
    return raw_email.strip().lower()


def validate_email_format(email: str) -> str:
    """Return 'valid_format' if email matches syntax rules (never claims deliverability)."""
    if STRICT_EMAIL_REGEX.fullmatch(email):
        return "valid_format"
    return "unverified"


def normalize_phone_key(raw_phone: str) -> str:
    """Extract digits only for deduplicating equivalent phone representations."""
    return re.sub(r"\D", "", raw_phone)


def validate_phone_format(phone: str) -> str:
    """Return 'valid_format' if phone has 7-15 digits, else 'unverified'."""
    digits = normalize_phone_key(phone)
    if 7 <= len(digits) <= 15:
        return "valid_format"
    return "unverified"


def _pick_best_company_name(extractions: list[PageExtraction]) -> SourcedValue | None:
    """Select the cleanest company name, preferring earlier (homepage) extractions."""
    for ext in extractions:
        if ext.company_name and ext.company_name.value:
            cleaned = clean_company_name(ext.company_name.value)
            if cleaned:
                return SourcedValue(value=cleaned, source_url=ext.company_name.source_url)
    return None


def _pick_best_description(extractions: list[PageExtraction]) -> SourcedValue | None:
    """Select the most informative description across crawled pages."""
    candidates = [
        ext.description
        for ext in extractions
        if ext.description and ext.description.value
    ]
    if not candidates:
        return None
    # Prefer homepage/about if length is reasonable; otherwise pick longest up to 500 chars.
    return max(candidates, key=lambda item: min(len(item.value), 500))


def _pick_best_industry(extractions: list[PageExtraction]) -> SourcedValue | None:
    """Select the first identified industry across crawled pages."""
    for ext in extractions:
        if ext.industry and ext.industry.value:
            return ext.industry
    return None


def _pick_best_location(extractions: list[PageExtraction]) -> LocationInfo | None:
    """Select the most complete LocationInfo (most populated fields)."""
    candidates = [ext.location for ext in extractions if ext.location]
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda loc: sum(bool(v) for v in (loc.address, loc.city, loc.country)),
    )


def clean_company_lead(
    extractions: list[PageExtraction],
    domain: str,
) -> CleanedCompanyLead:
    """Merge, normalize, deduplicate, and format-validate extracted page data."""
    lead = CleanedCompanyLead(
        company_name=_pick_best_company_name(extractions),
        website=domain,
        description=_pick_best_description(extractions),
        industry=_pick_best_industry(extractions),
        location=_pick_best_location(extractions),
    )

    seen_emails: set[str] = set()
    seen_phone_keys: set[str] = set()
    seen_social_urls: set[str] = set()

    for ext in extractions:
        for email_item in ext.emails:
            normalized = normalize_email(email_item.value)
            if not normalized or normalized in seen_emails:
                continue
            email_domain = normalized.split("@")[-1] if "@" in normalized else ""
            if email_domain in PLACEHOLDER_DOMAINS and domain != email_domain:
                continue
            seen_emails.add(normalized)
            lead.emails.append(
                CleanedContact(
                    value=normalized,
                    source_url=email_item.source_url,
                    validation_status=validate_email_format(normalized),
                )
            )

        for phone_item in ext.phone_numbers:
            cleaned_phone = " ".join(phone_item.value.split())
            phone_key = normalize_phone_key(cleaned_phone)
            if not phone_key or phone_key in seen_phone_keys:
                continue
            seen_phone_keys.add(phone_key)
            lead.phone_numbers.append(
                CleanedContact(
                    value=cleaned_phone,
                    source_url=phone_item.source_url,
                    validation_status=validate_phone_format(cleaned_phone),
                )
            )

        for social in ext.social_links:
            if social.url in seen_social_urls:
                continue
            seen_social_urls.add(social.url)
            lead.social_links.append(social)

    return lead
