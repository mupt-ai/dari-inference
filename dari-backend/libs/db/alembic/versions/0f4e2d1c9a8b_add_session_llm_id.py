"""add session llm id

Revision ID: 0f4e2d1c9a8b
Revises: f41d2c9b7a6e
Create Date: 2026-05-13
"""

from alembic import op
import sqlalchemy as sa


revision = "0f4e2d1c9a8b"
down_revision = "f41d2c9b7a6e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column("sessions", sa.Column("llm_id", sa.Text(), nullable=True))


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("sessions", "llm_id")
