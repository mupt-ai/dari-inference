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


class FileTooLargeError(RuntimeError):
    """Raised when an uploaded file exceeds the configured size limit."""


class SessionNotFoundError(LookupError):
    """Raised when a session does not exist."""


class SessionAccessError(PermissionError):
    """Raised when a principal cannot access a session."""


class MessageNotFoundError(LookupError):
    """Raised when a message does not exist for a session."""


class MessageWaitTimeoutError(TimeoutError):
    """Raised when sync execution does not reach a terminal message in time."""
