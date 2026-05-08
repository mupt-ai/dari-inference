"""add session internet access

Revision ID: 3e9f2a1b6c7d
Revises: 3f9d2c1a7b65
Create Date: 2026-05-08 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "3e9f2a1b6c7d"
down_revision = "3f9d2c1a7b65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column(
            "internet_access",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("sessions", "internet_access")
