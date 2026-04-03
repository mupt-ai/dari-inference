"""ORM models for durable Agent Host resources."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


class MessageStatus(str, Enum):
    """Supported message lifecycle states."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


MESSAGE_STATUS_VALUES = tuple(status.value for status in MessageStatus)
MESSAGE_STATUS_SQL = ", ".join(f"'{status}'" for status in MESSAGE_STATUS_VALUES)


class Agent(Base):
    """Hosted agent definition with one stable public handle."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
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
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    source_bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent: Mapped[Agent] = relationship(
        back_populates="versions",
        foreign_keys=[agent_id],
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
        order_by="Message.created_at",
    )
    last_message: Mapped["Message | None"] = relationship(
        foreign_keys=[last_message_id],
        post_update=True,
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
    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    message_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata",
        JSONB,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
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
