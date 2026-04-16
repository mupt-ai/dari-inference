"""Application-layer exceptions."""


class SourceSnapshotNotFoundError(LookupError):
    """Raised when a source snapshot does not exist."""


class SourceSnapshotAccessError(PermissionError):
    """Raised when a principal cannot access a source snapshot."""


class SourceSnapshotNotReadyError(RuntimeError):
    """Raised when a snapshot has not reached the ready state."""


class SourceSnapshotFinalizeError(RuntimeError):
    """Raised when inline snapshot ingestion fails verification."""


class SourceSnapshotInUseError(RuntimeError):
    """Raised when a source snapshot is already referenced by a version."""


class AgentNotFoundError(LookupError):
    """Raised when an agent does not exist."""


class AgentAccessError(PermissionError):
    """Raised when a principal cannot publish to an agent."""


class OrganizationNotFoundError(LookupError):
    """Raised when an organization does not exist."""


class OrganizationAccessError(PermissionError):
    """Raised when a user cannot access an organization."""


class OrganizationPermissionError(PermissionError):
    """Raised when a user lacks permission for an organization action."""


class OrganizationInvitationError(RuntimeError):
    """Raised when an invitation cannot be created or applied."""


class OrganizationApiKeyNotFoundError(LookupError):
    """Raised when an organization API key does not exist."""


class OrganizationCredentialNotFoundError(LookupError):
    """Raised when an organization credential does not exist."""


class StorageBindingNotFoundError(LookupError):
    """Raised when an organization storage binding does not exist."""


class StorageBindingAccessError(PermissionError):
    """Raised when a principal cannot access a storage binding."""


class StorageBindingValidationError(ValueError):
    """Raised when storage binding input or compatibility checks fail."""


class ExecutionBackendNotFoundError(LookupError):
    """Raised when an execution backend does not exist."""


class ExecutionBackendAccessError(PermissionError):
    """Raised when a principal cannot access an execution backend."""


class ExecutionBackendValidationError(ValueError):
    """Raised when execution backend input or compatibility checks fail."""


class ExecutionBackendPlatformError(RuntimeError):
    """Raised when the current environment cannot support an execution backend."""


class RuntimeEnvironmentResolutionError(RuntimeError):
    """Raised when runtime environment preparation cannot complete."""


class RuntimeImageBuildError(RuntimeError):
    """Raised when a runtime image build fails for user-actionable reasons."""


class RuntimeImageBuildPlatformError(RuntimeError):
    """Raised when the platform cannot complete a runtime image build."""


class PreparedRuntimeBuildError(RuntimeError):
    """Raised when provider runtime preparation fails for user-actionable reasons."""


class PreparedRuntimeBuildPlatformError(RuntimeError):
    """Raised when the platform cannot complete prepared runtime creation."""


class ManifestValidationError(ValueError):
    """Raised when an agent manifest fails publish-time validation."""


class FileTooLargeError(RuntimeError):
    """Raised when an uploaded file exceeds the configured size limit."""


class FileNotFoundError(LookupError):
    """Raised when an uploaded file does not exist."""


class FileAccessError(PermissionError):
    """Raised when a principal cannot access an uploaded file."""


class SessionNotFoundError(LookupError):
    """Raised when a session does not exist."""


class SessionAccessError(PermissionError):
    """Raised when a principal cannot access a session."""


class MessageNotFoundError(LookupError):
    """Raised when a message does not exist for a session."""


class MessageWaitTimeoutError(TimeoutError):
    """Raised when sync execution does not reach a terminal message in time."""
