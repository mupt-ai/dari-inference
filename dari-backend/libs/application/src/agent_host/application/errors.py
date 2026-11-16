"""Application-layer exceptions."""

from datetime import datetime


class ExpectedUserError(Exception):
    """Marker for errors caused by user input or configuration."""


class UserInputError(ValueError, ExpectedUserError):
    """Raised when application-level user input validation fails."""


class PersonalSubscriptionUnavailableError(UserInputError):
    """Raised when a router requires a personal subscription it cannot use."""

    code = "personal_subscription_unavailable"


class LinkGrantUnavailableError(PersonalSubscriptionUnavailableError):
    """Raised when a Dari Link grant's subscriptions serve nothing now.

    ``code`` is ``subscription_exhausted`` (with ``resets_at`` when known),
    ``grant_budget_exhausted`` (with ``resets_at``), ``subscription_client_mismatch``,
    or ``model_not_granted``.
    """

    def __init__(
        self, code: str, message: str, resets_at: datetime | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.resets_at = resets_at


class OrganizationNotFoundError(LookupError, ExpectedUserError):
    """Raised when an organization does not exist."""


class EvalNotFoundError(LookupError, ExpectedUserError):
    """Raised when an eval scorecard does not exist."""


class RouterClientKeyConflictError(RuntimeError, ExpectedUserError):
    """Raised when an active router already owns an organization client key."""


class OrganizationAccessError(PermissionError):
    """Raised when a user cannot access an organization."""


class OrganizationPermissionError(PermissionError):
    """Raised when a user lacks permission for an organization action."""


class OrganizationMemberNotFoundError(LookupError):
    """Raised when an active organization membership does not exist."""


class OrganizationMemberRoleConflictError(RuntimeError):
    """Raised when a membership role change conflicts with current state."""


class OrganizationMembershipLimitExceededError(RuntimeError):
    """Raised when a user has reached the active organization membership cap."""


class OrganizationInvitationError(RuntimeError):
    """Raised when an invitation cannot be created or applied."""


class OrganizationInvitationEmailError(RuntimeError):
    """Raised when an invitation email cannot be sent."""


class OrganizationApiKeyNotFoundError(LookupError):
    """Raised when an organization API key does not exist."""


class OrganizationCredentialNotFoundError(LookupError, ExpectedUserError):
    """Raised when an organization credential does not exist."""
