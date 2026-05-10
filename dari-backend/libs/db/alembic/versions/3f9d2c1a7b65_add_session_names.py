"""add session names

Revision ID: 3f9d2c1a7b65
Revises: 8c2a4f3b91d0
Create Date: 2026-05-08 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "3f9d2c1a7b65"
down_revision = "8c2a4f3b91d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("name", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_sessions_name_non_empty",
        "sessions",
        "name IS NULL OR name <> ''",
    )
    op.create_index(
        "ix_sessions_organization_id_name",
        "sessions",
        ["organization_id", "name"],
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_organization_id_name", table_name="sessions")
    op.drop_constraint(
        "ck_sessions_name_non_empty",
        "sessions",
        type_="check",
    )
    op.drop_column("sessions", "name")
