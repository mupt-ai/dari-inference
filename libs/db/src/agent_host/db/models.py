"""ORM models for Agent Host publish resources."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, Index, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_host.domain import (
    ArchiveFormat,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageProvider,
    generate_prefixed_id,
)

from .base import Base

ID_LENGTH = 40
NAME_LENGTH = 255
CHECKSUM_LENGTH = 64
BUCKET_LENGTH = 255
OBJECT_KEY_LENGTH = 1024


class Agent(Base):
    """Hosted agent definition with a stable URL across versions."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(
        String(ID_LENGTH),
        primary_key=True,
        default=lambda: generate_prefixed_id("agt"),
    )
    name: Mapped[str] = mapped_column(String(NAME_LENGTH), nullable=False)
    owner_principal_id: Mapped[str] = mapped_column(
        String(NAME_LENGTH), nullable=False
    )
    active_version_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "agent_versions.id",
            name="fk_agents_active_version_id",
            use_alter=True,
        ),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    versions: Mapped[list["AgentVersion"]] = relationship(
        back_populates="agent",
        cascade="all, delete-orphan",
        foreign_keys="AgentVersion.agent_id",
    )
    active_version: Mapped["AgentVersion | None"] = relationship(
        foreign_keys=[active_version_id],
        post_update=True,
    )

    __table_args__ = (
        Index("ix_agents_owner_principal_id", "owner_principal_id"),
    )


class SourceSnapshot(Base):
    """Immutable uploaded source archive for a publish."""

    __tablename__ = "source_snapshots"

    id: Mapped[str] = mapped_column(
        String(ID_LENGTH),
        primary_key=True,
        default=lambda: generate_prefixed_id("src"),
    )
    status: Mapped[SourceSnapshotStatus] = mapped_column(
        Enum(
            SourceSnapshotStatus,
            name="source_snapshot_status",
            native_enum=False,
        ),
        nullable=False,
    )
    storage_provider: Mapped[StorageProvider] = mapped_column(
        Enum(StorageProvider, name="storage_provider", native_enum=False),
        nullable=False,
    )
    bucket: Mapped[str] = mapped_column(String(BUCKET_LENGTH), nullable=False)
    object_key: Mapped[str] = mapped_column(
        String(OBJECT_KEY_LENGTH), nullable=False, unique=True
    )
    archive_format: Mapped[ArchiveFormat] = mapped_column(
        Enum(ArchiveFormat, name="archive_format", native_enum=False),
        nullable=False,
    )
    size_bytes: Mapped[int] = mapped_column(nullable=False)
    archive_sha256: Mapped[str] = mapped_column(
        String(CHECKSUM_LENGTH), nullable=False
    )
    origin: Mapped[SourceSnapshotOrigin] = mapped_column(
        Enum(
            SourceSnapshotOrigin,
            name="source_snapshot_origin",
            native_enum=False,
        ),
        nullable=False,
    )
    git_commit_sha: Mapped[str | None] = mapped_column(
        String(NAME_LENGTH), nullable=True
    )
    git_ref: Mapped[str | None] = mapped_column(String(NAME_LENGTH), nullable=True)
    git_dirty: Mapped[bool | None] = mapped_column(nullable=True)
    ci_provider: Mapped[str | None] = mapped_column(
        String(NAME_LENGTH), nullable=True
    )
    ci_run_id: Mapped[str | None] = mapped_column(
        String(NAME_LENGTH), nullable=True
    )
    ci_run_url: Mapped[str | None] = mapped_column(
        String(OBJECT_KEY_LENGTH), nullable=True
    )
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    created_by_principal_id: Mapped[str] = mapped_column(
        String(NAME_LENGTH), nullable=False
    )
    failure_reason: Mapped[str | None] = mapped_column(
        String(OBJECT_KEY_LENGTH), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    uploaded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    versions: Mapped[list["AgentVersion"]] = relationship(
        back_populates="source_snapshot"
    )

    __table_args__ = (
        Index(
            "ix_source_snapshots_created_by_principal_id",
            "created_by_principal_id",
        ),
        Index("ix_source_snapshots_status", "status"),
    )


class AgentVersion(Base):
    """Immutable published version of an agent."""

    __tablename__ = "agent_versions"

    id: Mapped[str] = mapped_column(
        String(ID_LENGTH),
        primary_key=True,
        default=lambda: generate_prefixed_id("ver"),
    )
    agent_id: Mapped[str] = mapped_column(
        ForeignKey("agents.id", name="fk_agent_versions_agent_id"),
        nullable=False,
    )
    source_snapshot_id: Mapped[str] = mapped_column(
        ForeignKey(
            "source_snapshots.id", name="fk_agent_versions_source_snapshot_id"
        ),
        nullable=False,
    )
    manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    runtime_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )
    created_by_principal_id: Mapped[str] = mapped_column(
        String(NAME_LENGTH), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    agent: Mapped[Agent] = relationship(
        back_populates="versions", foreign_keys=[agent_id]
    )
    source_snapshot: Mapped[SourceSnapshot] = relationship(
        back_populates="versions"
    )

    __table_args__ = (
        Index("ix_agent_versions_agent_id", "agent_id"),
        Index("ix_agent_versions_source_snapshot_id", "source_snapshot_id"),
    )
