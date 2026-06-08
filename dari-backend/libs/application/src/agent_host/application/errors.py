"""Application-layer exceptions."""


class ExpectedUserError(Exception):
    """Marker for errors caused by user input or configuration.

    Why: the worker activity interceptor translates any subclass into a
    non-retryable Temporal ApplicationError and suppresses Sentry paging,
    so the failure surfaces as a user-visible failed turn instead of
    burning retries and on-call noise.
    """


class UserInputError(ValueError, ExpectedUserError):
    """Raised when application-level user input validation fails."""


class SourceSnapshotNotFoundError(LookupError, ExpectedUserError):
    """Raised when a source snapshot does not exist."""


class SourceSnapshotAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot access a source snapshot."""


class SourceSnapshotNotReadyError(RuntimeError, ExpectedUserError):
    """Raised when a snapshot has not reached the ready state."""


class SourceSnapshotFinalizeError(RuntimeError):
    """Raised when inline snapshot ingestion fails verification."""


class SourceSnapshotInUseError(RuntimeError):
    """Raised when a source snapshot is already referenced by a version."""


class AgentNotFoundError(LookupError, ExpectedUserError):
    """Raised when an agent does not exist."""


class AgentAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot publish to an agent."""


class AgentNameAmbiguousError(RuntimeError, ExpectedUserError):
    """Raised when deploy-by-name cannot choose one existing agent."""

    def __init__(self, *, name: str, agents: list[dict[str, str]]) -> None:
        self.name = name
        self.agents = agents
        super().__init__(
            f"Multiple agents named {name!r} exist in this organization. "
            "Deploy with an explicit agent id."
        )


class VersionNotFoundError(LookupError, ExpectedUserError):
    """Raised when an agent version does not exist."""


class AgentDeletedError(RuntimeError, ExpectedUserError):
    """Raised when a write targets a session whose agent has been deleted."""


class OrganizationNotFoundError(LookupError, ExpectedUserError):
    """Raised when an organization does not exist."""


class EvalNotFoundError(LookupError, ExpectedUserError):
    """Raised when an eval scorecard does not exist."""


class OrganizationAccessError(PermissionError):
    """Raised when a user cannot access an organization."""


class OrganizationPermissionError(PermissionError):
    """Raised when a user lacks permission for an organization action."""


class OrganizationMembershipLimitExceededError(RuntimeError):
    """Raised when a user has reached the active organization membership cap."""


class OrganizationOutstandingMessageLimitExceededError(RuntimeError, ExpectedUserError):
    """Raised when an organization has too many queued or active messages."""

    def __init__(self, *, organization_id: str, limit: int, outstanding: int) -> None:
        self.organization_id = organization_id
        self.limit = limit
        self.outstanding = outstanding
        super().__init__(
            "This organization already has "
            f"{outstanding} queued or active messages. Wait for one to finish "
            "before sending another."
        )


class OrganizationInvitationError(RuntimeError):
    """Raised when an invitation cannot be created or applied."""


class OrganizationInvitationEmailError(RuntimeError):
    """Raised when an invitation email cannot be sent."""


class OrganizationApiKeyNotFoundError(LookupError):
    """Raised when an organization API key does not exist."""


class RoutingApiKeyNotFoundError(LookupError):
    """Raised when a routing API key does not exist."""


class OrganizationCredentialNotFoundError(LookupError, ExpectedUserError):
    """Raised when an organization credential does not exist."""


class OrganizationCreditExhaustedError(RuntimeError, ExpectedUserError):
    """Raised when an organization has no credits remaining for new work."""


class StorageBindingNotFoundError(LookupError, ExpectedUserError):
    """Raised when an organization storage binding does not exist."""


class StorageBindingAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot access a storage binding."""


class StorageBindingValidationError(UserInputError):
    """Raised when storage binding input or compatibility checks fail."""


class RuntimeEnvironmentResolutionError(RuntimeError, ExpectedUserError):
    """Raised when runtime environment preparation cannot complete."""


class PreparedRuntimeBuildError(RuntimeError):
    """Raised when provider runtime preparation fails for user-actionable reasons."""


class PreparedRuntimeBuildPlatformError(RuntimeError):
    """Raised when the platform cannot complete prepared runtime creation."""


class ManifestValidationError(ValueError, ExpectedUserError):
    """Raised when an agent manifest fails publish-time validation."""


class FileTooLargeError(RuntimeError):
    """Raised when an uploaded file exceeds the configured size limit."""


class FileNotFoundError(LookupError, ExpectedUserError):
    """Raised when an uploaded file does not exist."""


class FileAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot access an uploaded file."""


class SessionNotFoundError(LookupError, ExpectedUserError):
    """Raised when a session does not exist."""


class SessionAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot access a session."""


class SessionBatchNotFoundError(LookupError, ExpectedUserError):
    """Raised when a session batch does not exist."""


class SessionBatchAccessError(PermissionError, ExpectedUserError):
    """Raised when a principal cannot access a session batch."""


class WorkspaceArchiveUnavailableError(RuntimeError):
    """Raised when a session workspace cannot currently be archived."""


class WorkspaceArchivePathError(ValueError):
    """Raised when a requested workspace archive path is invalid or missing."""


class MessageNotFoundError(LookupError, ExpectedUserError):
    """Raised when a message does not exist for a session."""


class ToolResultConflictError(RuntimeError, ExpectedUserError):
    """Raised when an external tool result does not match a pending call."""
