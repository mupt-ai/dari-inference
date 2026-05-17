"""add session batches and metadata

Revision ID: 6d7e8f9a0b12
Revises: 5b6c7d8e9f01
Create Date: 2026-05-15
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


JSON_TYPE = postgresql.JSONB().with_variant(sa.JSON(), "sqlite")


revision = "6d7e8f9a0b12"
down_revision = "5b6c7d8e9f01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column("sessions", sa.Column("metadata_json", JSON_TYPE, nullable=True))

    op.create_table(
        "session_batches",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'partial_failed')",
            name="ck_session_batches_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_session_batches_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_session_batches_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_session_batches_created_by_user_id",
        "session_batches",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_batches_organization_id",
        "session_batches",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_batches_organization_id_created_at",
        "session_batches",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ux_session_batches_organization_id_idempotency_key",
        "session_batches",
        ["organization_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )

    op.create_table(
        "session_batch_items",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("batch_id", sa.Text(), nullable=False),
        sa.Column("item_index", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=True),
        sa.Column("agent_id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=True),
        sa.Column("llm_id", sa.Text(), nullable=True),
        sa.Column("metadata_json", JSON_TYPE, nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "item_index >= 0",
            name="ck_session_batch_items_item_index_non_negative",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'partial_failed')",
            name="ck_session_batch_items_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["session_batches.id"],
            name="fk_session_batch_items_batch_id_session_batches",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_session_batch_items_session_id_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "batch_id",
            "item_index",
            name="uq_session_batch_items_batch_id_item_index",
        ),
        sa.UniqueConstraint(
            "batch_id",
            "session_id",
            name="uq_session_batch_items_batch_id_session_id",
        ),
    )
    op.create_index(
        "ix_session_batch_items_agent_id",
        "session_batch_items",
        ["agent_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_batch_items_batch_id",
        "session_batch_items",
        ["batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_batch_items_session_id",
        "session_batch_items",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_session_batch_items_version_id",
        "session_batch_items",
        ["version_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index("ix_session_batch_items_version_id", table_name="session_batch_items")
    op.drop_index("ix_session_batch_items_session_id", table_name="session_batch_items")
    op.drop_index("ix_session_batch_items_batch_id", table_name="session_batch_items")
    op.drop_index("ix_session_batch_items_agent_id", table_name="session_batch_items")
    op.drop_table("session_batch_items")
    op.drop_index(
        "ux_session_batches_organization_id_idempotency_key",
        table_name="session_batches",
    )
    op.drop_index(
        "ix_session_batches_organization_id_created_at",
        table_name="session_batches",
    )
    op.drop_index("ix_session_batches_organization_id", table_name="session_batches")
    op.drop_index("ix_session_batches_created_by_user_id", table_name="session_batches")
    op.drop_table("session_batches")
    op.drop_column("sessions", "metadata_json")
