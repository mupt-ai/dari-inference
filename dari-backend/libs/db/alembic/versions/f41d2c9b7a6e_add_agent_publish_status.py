"""add agent publish status

Revision ID: f41d2c9b7a6e
Revises: 7a9c1e2d3f40
Create Date: 2026-05-13 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "f41d2c9b7a6e"
down_revision = "7a9c1e2d3f40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agents",
        sa.Column(
            "publish_status",
            sa.Text(),
            server_default="ready",
            nullable=False,
        ),
    )
    op.add_column(
        "agents",
        sa.Column("publish_failure_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agents", "publish_failure_reason")
    op.drop_column("agents", "publish_status")
