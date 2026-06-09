"""Organization-related domain types."""

from __future__ import annotations

from enum import Enum
import re
import unicodedata


class UserAccessStatus(str, Enum):
    """Supported platform access states for logged-in users."""

    PENDING = "pending"
    APPROVED = "approved"


class OrganizationRole(str, Enum):
    """Supported organization membership roles."""

    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"


class OrganizationApiKeyKind(str, Enum):
    """Supported organization API key kinds."""

    MANAGED_CLI = "managed_cli"
    MANUAL = "manual"


_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def slugify_name(value: str) -> str:
    """Build a stable URL-safe slug from a human-entered name."""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    slug_source = ascii_text.strip().lower()
    slug = _NON_ALNUM_RE.sub("-", slug_source).strip("-")
    if not slug:
        raise ValueError("Organization name must contain at least one letter or digit.")
    return slug
