"""Add immutable source snapshot storage for published versions."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_source_snapshots"
down_revision: str | None = "0001_baseline"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Apply the source snapshot migration."""
    op.add_column(
        "agents",
        sa.Column("owner_principal_id", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_agents_owner_principal_id",
        "agents",
        ["owner_principal_id"],
        unique=False,
    )

    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.Text(), nullable=False),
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
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column(
            "archive_format",
            sa.Enum("tar.gz", name="archive_format", native_enum=False),
            nullable=False,
        ),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("archive_sha256", sa.Text(), nullable=False),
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
        sa.Column("git_commit_sha", sa.Text(), nullable=True),
        sa.Column("git_ref", sa.Text(), nullable=True),
        sa.Column("git_dirty", sa.Boolean(), nullable=True),
        sa.Column("ci_provider", sa.Text(), nullable=True),
        sa.Column("ci_run_id", sa.Text(), nullable=True),
        sa.Column("ci_run_url", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_by_principal_id", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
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

    op.add_column(
        "versions",
        sa.Column("source_snapshot_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "versions",
        sa.Column(
            "runtime_metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "versions",
        sa.Column("created_by_principal_id", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_versions_source_snapshot_id",
        "versions",
        ["source_snapshot_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_versions_source_snapshot_id_source_snapshots",
        "versions",
        "source_snapshots",
        ["source_snapshot_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Revert the source snapshot migration."""
    op.drop_constraint(
        "fk_versions_source_snapshot_id_source_snapshots",
        "versions",
        type_="foreignkey",
    )
    op.drop_index("ix_versions_source_snapshot_id", table_name="versions")
    op.drop_column("versions", "created_by_principal_id")
    op.drop_column("versions", "runtime_metadata_json")
    op.drop_column("versions", "source_snapshot_id")

    op.drop_index(
        "ix_source_snapshots_status",
        table_name="source_snapshots",
    )
    op.drop_index(
        "ix_source_snapshots_created_by_principal_id",
        table_name="source_snapshots",
    )
    op.drop_table("source_snapshots")

    op.drop_index("ix_agents_owner_principal_id", table_name="agents")
    op.drop_column("agents", "owner_principal_id")
