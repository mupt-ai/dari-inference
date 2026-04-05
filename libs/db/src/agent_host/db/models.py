"""ORM models for durable Agent Host resources."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SQLEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_host.domain import (
    ArchiveFormat,
    MessageStatus,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageProvider,
)

from .base import Base

JSON_TYPE = JSONB().with_variant(JSON(), "sqlite")
MESSAGE_STATUS_VALUES = tuple(status.value for status in MessageStatus)
MESSAGE_STATUS_SQL = ", ".join(f"'{status}'" for status in MESSAGE_STATUS_VALUES)
SESSION_EXECUTION_STATE_VALUES = ("idle", "active")
SESSION_EXECUTION_STATE_SQL = ", ".join(
    f"'{state}'" for state in SESSION_EXECUTION_STATE_VALUES
)


class Agent(Base):
    """Hosted agent definition with one stable public handle."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    owner_principal_id: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        index=True,
    )
    active_version_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "versions.id",
            name="fk_agents_active_version_id_versions",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    versions: Mapped[list["Version"]] = relationship(
        back_populates="agent",
        foreign_keys="Version.agent_id",
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="agent",
        foreign_keys="Session.agent_id",
    )
    active_version: Mapped["Version | None"] = relationship(
        foreign_keys=[active_version_id],
        post_update=True,
    )


class SourceSnapshot(Base):
    """Immutable uploaded source archive for a publish."""

    __tablename__ = "source_snapshots"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[SourceSnapshotStatus] = mapped_column(
        SQLEnum(
            SourceSnapshotStatus,
            name="source_snapshot_status",
            native_enum=False,
        ),
        nullable=False,
    )
    storage_provider: Mapped[StorageProvider] = mapped_column(
        SQLEnum(StorageProvider, name="storage_provider", native_enum=False),
        nullable=False,
    )
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    archive_format: Mapped[ArchiveFormat] = mapped_column(
        SQLEnum(ArchiveFormat, name="archive_format", native_enum=False),
        nullable=False,
    )
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    archive_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[SourceSnapshotOrigin] = mapped_column(
        SQLEnum(
            SourceSnapshotOrigin,
            name="source_snapshot_origin",
            native_enum=False,
        ),
        nullable=False,
    )
    git_commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_dirty: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ci_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    ci_run_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    ci_run_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    created_by_principal_id: Mapped[str] = mapped_column(Text, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    uploaded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    versions: Mapped[list["Version"]] = relationship(
        back_populates="source_snapshot",
        foreign_keys="Version.source_snapshot_id",
    )

    __table_args__ = (
        Index(
            "ix_source_snapshots_created_by_principal_id",
            "created_by_principal_id",
        ),
        Index("ix_source_snapshots_status", "status"),
    )


class Version(Base):
    """Immutable published version of an agent."""

    __tablename__ = "versions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "agents.id", name="fk_versions_agent_id_agents", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    source_snapshot_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "source_snapshots.id",
            name="fk_versions_source_snapshot_id_source_snapshots",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON_TYPE, nullable=False)
    source_bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    runtime_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE,
        nullable=True,
    )
    created_by_principal_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent: Mapped[Agent] = relationship(
        back_populates="versions",
        foreign_keys=[agent_id],
    )
    source_snapshot: Mapped["SourceSnapshot | None"] = relationship(
        back_populates="versions",
        foreign_keys=[source_snapshot_id],
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="version",
        foreign_keys="Session.version_id",
    )


class Session(Base):
    """Durable session pinned to one agent version."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint(
            f"last_message_status IS NULL OR last_message_status IN ({MESSAGE_STATUS_SQL})",
            name="ck_sessions_last_message_status_valid",
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "agents.id", name="fk_sessions_agent_id_agents", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    version_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "versions.id", name="fk_sessions_version_id_versions", ondelete="RESTRICT"
        ),
        nullable=False,
        index=True,
    )
    last_message_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey(
            "messages.id",
            name="fk_sessions_last_message_id_messages",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        nullable=True,
        index=True,
    )
    last_message_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent: Mapped[Agent] = relationship(
        back_populates="sessions",
        foreign_keys=[agent_id],
    )
    version: Mapped[Version] = relationship(
        back_populates="sessions",
        foreign_keys=[version_id],
    )
    messages: Mapped[list["Message"]] = relationship(
        back_populates="session",
        foreign_keys="Message.session_id",
        order_by="Message.sequence_number",
    )
    last_message: Mapped["Message | None"] = relationship(
        foreign_keys=[last_message_id],
        post_update=True,
    )
    execution: Mapped["SessionExecution | None"] = relationship(
        back_populates="session",
        uselist=False,
        foreign_keys="SessionExecution.session_id",
    )


class Message(Base):
    """One durable turn appended to a session."""

    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({MESSAGE_STATUS_SQL})",
            name="ck_messages_status_valid",
        ),
        CheckConstraint("attempt >= 1", name="ck_messages_attempt_positive"),
        CheckConstraint(
            "sequence_number >= 1",
            name="ck_messages_sequence_number_positive",
        ),
        UniqueConstraint(
            "session_id",
            "sequence_number",
            name="uq_messages_session_id_sequence_number",
        ),
        Index("ix_messages_session_id_created_at", "session_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id", name="fk_messages_session_id_sessions", ondelete="RESTRICT"
        ),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=False)
    message_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSON_TYPE,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    session: Mapped[Session] = relationship(
        back_populates="messages",
        foreign_keys=[session_id],
    )


class SessionExecution(Base):
    """Durable lease record for one active session processor."""

    __tablename__ = "session_executions"
    __table_args__ = (
        CheckConstraint(
            f"state IN ({SESSION_EXECUTION_STATE_SQL})",
            name="ck_session_executions_state_valid",
        ),
    )

    session_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "sessions.id",
            name="fk_session_executions_session_id_sessions",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    lease_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    session: Mapped[Session] = relationship(
        back_populates="execution",
        foreign_keys=[session_id],
    )


class File(Base):
    """Uploaded file metadata stored by the platform."""

    __tablename__ = "files"
    __table_args__ = (
        CheckConstraint("size_bytes >= 0", name="ck_files_size_bytes_non_negative"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
