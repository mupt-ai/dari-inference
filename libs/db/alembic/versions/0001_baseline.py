"""Baseline migration."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Apply the baseline migration."""
    op.create_table(
        "agents",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("owner_principal_id", sa.String(length=255), nullable=False),
        sa.Column("active_version_id", sa.String(length=40), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_agents_owner_principal_id",
        "agents",
        ["owner_principal_id"],
        unique=False,
    )

    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending_upload",
                "ready",
                "failed",
                name="source_snapshot_status",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "storage_provider",
            sa.Enum("gcs", name="storage_provider", native_enum=False),
            nullable=False,
        ),
        sa.Column("bucket", sa.String(length=255), nullable=False),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column(
            "archive_format",
            sa.Enum("tar.gz", name="archive_format", native_enum=False),
            nullable=False,
        ),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("archive_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "origin",
            sa.Enum(
                "local_cli",
                "ci",
                name="source_snapshot_origin",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("git_commit_sha", sa.String(length=255), nullable=True),
        sa.Column("git_ref", sa.String(length=255), nullable=True),
        sa.Column("git_dirty", sa.Boolean(), nullable=True),
        sa.Column("ci_provider", sa.String(length=255), nullable=True),
        sa.Column("ci_run_id", sa.String(length=255), nullable=True),
        sa.Column("ci_run_url", sa.String(length=1024), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_by_principal_id", sa.String(length=255), nullable=False),
        sa.Column("failure_reason", sa.String(length=1024), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("object_key"),
    )
    op.create_index(
        "ix_source_snapshots_created_by_principal_id",
        "source_snapshots",
        ["created_by_principal_id"],
        unique=False,
    )
    op.create_index(
        "ix_source_snapshots_status",
        "source_snapshots",
        ["status"],
        unique=False,
    )

    op.create_table(
        "agent_versions",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("agent_id", sa.String(length=40), nullable=False),
        sa.Column("source_snapshot_id", sa.String(length=40), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("runtime_metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_by_principal_id", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"], ["agents.id"], name="fk_agent_versions_agent_id"
        ),
        sa.ForeignKeyConstraint(
            ["source_snapshot_id"],
            ["source_snapshots.id"],
            name="fk_agent_versions_source_snapshot_id",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_agent_versions_agent_id",
        "agent_versions",
        ["agent_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_versions_source_snapshot_id",
        "agent_versions",
        ["source_snapshot_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_agents_active_version_id",
        "agents",
        "agent_versions",
        ["active_version_id"],
        ["id"],
    )


def downgrade() -> None:
    """Revert the baseline migration."""
    op.drop_constraint("fk_agents_active_version_id", "agents", type_="foreignkey")
    op.drop_index("ix_agent_versions_source_snapshot_id", table_name="agent_versions")
    op.drop_index("ix_agent_versions_agent_id", table_name="agent_versions")
    op.drop_table("agent_versions")
    op.drop_index(
        "ix_source_snapshots_status", table_name="source_snapshots"
    )
    op.drop_index(
        "ix_source_snapshots_created_by_principal_id",
        table_name="source_snapshots",
    )
    op.drop_table("source_snapshots")
    op.drop_index("ix_agents_owner_principal_id", table_name="agents")
    op.drop_table("agents")
