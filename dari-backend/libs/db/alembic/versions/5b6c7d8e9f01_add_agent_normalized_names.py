"""add agent normalized names

Revision ID: 5b6c7d8e9f01
Revises: 0f4e2d1c9a8b
Create Date: 2026-05-14
"""

from alembic import op
import sqlalchemy as sa


revision = "5b6c7d8e9f01"
down_revision = "0f4e2d1c9a8b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column("agents", sa.Column("name_normalized", sa.Text(), nullable=True))
    op.execute(
        "UPDATE agents "
        "SET name_normalized = lower(regexp_replace(btrim(name), '\\s+', ' ', 'g'))"
    )
    op.alter_column("agents", "name_normalized", nullable=False)
    op.create_index(
        "ix_agents_organization_name_normalized",
        "agents",
        ["organization_id", "name_normalized"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index("ix_agents_organization_name_normalized", table_name="agents")
    op.drop_column("agents", "name_normalized")
