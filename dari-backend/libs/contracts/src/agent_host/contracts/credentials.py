"""Contracts for organization credential management."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
import json
from typing import Any, Literal


CredentialKind = Literal["secret", "oauth"]
CredentialScope = Literal["organization", "user"]
CredentialAuthScheme = Literal[
    "api_key", "aws_sigv4", "aws_assume_role", "azure_api_key", "oauth"
]


class SubscriptionOAuthProvider(StrEnum):
    """Subscription provider supported by the credential OAuth flow."""

    OPENAI_CODEX = "openai_codex"
    ANTHROPIC_CLAUDE_CODE = "anthropic_claude_code"
    META_MUSE = "meta_muse"
    OPENCODE_GO = "opencode_go"
    GITHUB_COPILOT = "github_copilot"
    XAI_GROK = "xai_grok"
    VERCEL_TOKEN_PASS = "vercel_token_pass"


FIVE_HOUR_MINUTES = 5 * 60
WEEK_MINUTES = 7 * 24 * 60
MONTH_MINUTES = 30 * 24 * 60

# A model family's own window is named for the family's catalog models.
_MODEL_FAMILY_NAMES = {"fable": "Claude Fable"}


@dataclass(frozen=True, slots=True)
class SubscriptionUsageWindow:
    """One quota window of a subscription: its length, share used, and reset."""

    minutes: int
    utilization: float
    resets_at: datetime
    model_family: Literal["fable"] | None = None

    @property
    def label(self) -> str:
        """What to call the window: 5 Hour, Weekly, Monthly, Claude Fable Weekly."""
        if self.minutes == WEEK_MINUTES:
            length = "Weekly"
        elif self.minutes == MONTH_MINUTES:
            length = "Monthly"
        elif self.minutes % (24 * 60) == 0:
            length = f"{self.minutes // (24 * 60)} Day"
        elif self.minutes % 60 == 0:
            length = f"{self.minutes // 60} Hour"
        else:
            length = f"{self.minutes} Minute"
        if self.model_family is None:
            return length
        return f"{_MODEL_FAMILY_NAMES[self.model_family]} {length}"


@dataclass(frozen=True, slots=True)
class SubscriptionUsage:
    """How much of its quota a subscription last reported used.

    ``utilization`` and ``resets_at`` are the tightest window's; ``windows``
    lists every window that has not reset, shortest first.
    """

    utilization: float
    resets_at: datetime
    windows: tuple[SubscriptionUsageWindow, ...] = ()
    # Plan and workspace read with the usage, so the label stays current
    # between token refreshes; keys of `SubscriptionOAuthCredential.safe_metadata`.
    account: dict[str, str] = field(default_factory=dict)

    @staticmethod
    def from_windows(
        windows: Iterable[SubscriptionUsageWindow], *, now: datetime
    ) -> SubscriptionUsage | None:
        """Usage from reported windows, dropping any already reset; None if none run."""
        running = tuple(
            sorted(
                (window for window in windows if window.resets_at > now),
                key=lambda window: (window.minutes, window.model_family or ""),
            )
        )
        if not running:
            return None
        binding = max(
            (window for window in running if window.model_family is None),
            key=lambda window: window.utilization,
            default=None,
        )
        return SubscriptionUsage(
            utilization=binding.utilization if binding else 0,
            resets_at=binding.resets_at if binding else running[0].resets_at,
            windows=running,
        )

    def metadata(self, *, observed_at: datetime) -> dict[str, str]:
        """The credential `safe_metadata` keys that store this reading."""
        return {
            "usage_utilization": f"{self.utilization:.4f}",
            "usage_resets_at": self.resets_at.astimezone(UTC).isoformat(),
            "usage_windows": json.dumps(
                [
                    {
                        **(
                            {"model_family": window.model_family}
                            if window.model_family
                            else {}
                        ),
                        "minutes": window.minutes,
                        "utilization": round(window.utilization, 4),
                        "resets_at": window.resets_at.astimezone(UTC).isoformat(),
                    }
                    for window in self.windows
                ]
            ),
            "usage_observed_at": observed_at.astimezone(UTC).isoformat(),
        }


@dataclass(frozen=True, slots=True)
class SubscriptionModelHold:
    """One model a subscription refused at its usage limit, until it resets."""

    model: str
    # The model's catalog name, for display.
    display_name: str
    unavailable_until: datetime
    reason: str


@dataclass(frozen=True, slots=True)
class OrganizationCredentialSummary:
    """Non-secret metadata for one organization credential."""

    id: str
    name: str
    label: str | None
    provider: str | None
    auth_scheme: CredentialAuthScheme | None
    safe_metadata: dict[str, Any]
    payload_version: int
    credential_kind: CredentialKind
    credential_scope: CredentialScope
    owner_user_id: str | None
    oauth_provider: SubscriptionOAuthProvider | None
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    unavailable_until: datetime | None = None
    unavailable_reason: str | None = None
    # Models held at their own usage limit while the plan serves the rest.
    model_holds: tuple[SubscriptionModelHold, ...] = ()
    # The one subscription for its provider that routing currently uses.
    subscription_active: bool = False
    auto_redeem_resets: bool = False
    deleted_at: datetime | None = None
    usage: SubscriptionUsage | None = None


@dataclass(frozen=True, slots=True)
class LocalSubscriptionSummary:
    """A plan a user's own gateway runs: hosted Dari holds its metadata, never its token."""

    id: str
    gateway_id: str
    gateway_name: str
    local_id: str
    provider: SubscriptionOAuthProvider
    label: str | None
    account_email: str | None
    plan: str | None
    connected_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    unavailable_until: datetime | None = None
    unavailable_reason: str | None = None
    model_holds: tuple[SubscriptionModelHold, ...] = ()
    usage: SubscriptionUsage | None = None


@dataclass(frozen=True, slots=True)
class CreateProviderCredentialRequest:
    """Create one typed provider credential."""

    label: str
    provider: str
    auth_scheme: CredentialAuthScheme
    value: str


@dataclass(frozen=True, slots=True)
class UpdateProviderCredentialRequest:
    """Update one typed provider credential."""

    label: str
    auth_scheme: CredentialAuthScheme | None = None
    value: str | None = None
    region: str | None = None
    endpoint: str | None = None


@dataclass(frozen=True, slots=True)
class UpsertOrganizationCredentialResult:
    """Result returned after storing one organization credential."""

    credential: OrganizationCredentialSummary
    created: bool


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthCredential:
    """Encrypted-at-rest OAuth material returned by a subscription provider."""

    provider: SubscriptionOAuthProvider
    access_token: str
    refresh_token: str
    expires_at: datetime
    account_id: str | None = None
    # Display-only; never persisted in the encrypted bundle.
    account_email: str | None = None
    plan: str | None = None
    renews_at: datetime | None = None
    # The ChatGPT workspace or Claude organization signed in to. One email can
    # belong to several, each its own subscription, so connections match on it.
    workspace_id: str | None = None
    workspace_name: str | None = None

    def safe_metadata(self) -> dict[str, str]:
        """The display-only account details shown with the subscription."""
        metadata = {
            "account_email": self.account_email,
            "workspace_id": self.workspace_id,
            "workspace_name": self.workspace_name,
            "plan": self.plan,
            "renews_at": self.renews_at.isoformat() if self.renews_at else None,
        }
        return {key: value for key, value in metadata.items() if value}


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthAuthorization:
    """Provider authorization instructions plus server-private flow state."""

    authorization_url: str
    expires_at: datetime
    flow_payload: dict[str, Any]
    user_code: str | None = None


@dataclass(frozen=True, slots=True)
class SubscriptionOAuthStart:
    """One browser authorization flow."""

    provider: SubscriptionOAuthProvider
    session_token: str
    authorization_url: str
    expires_at: datetime
    user_code: str | None = None
