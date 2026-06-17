"""add message run leases

Revision ID: ab12cd34ef56
Revises: 5f1c8a7d9b20
Create Date: 2026-06-16 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "ab12cd34ef56"
down_revision = "7c7f8101232c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("run_lease_owner", sa.Text(), nullable=True))
    op.add_column(
        "messages",
        sa.Column("run_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_messages_status_run_lease_expires_at",
        "messages",
        ["status", "run_lease_expires_at"],
    )
    op.create_index(
        "ux_messages_one_running_per_session",
        "messages",
        ["session_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
        sqlite_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("ux_messages_one_running_per_session", table_name="messages")
    op.drop_index("ix_messages_status_run_lease_expires_at", table_name="messages")
    op.drop_column("messages", "run_lease_expires_at")
    op.drop_column("messages", "run_lease_owner")
