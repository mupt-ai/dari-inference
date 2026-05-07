"""add storage binding names

Revision ID: 8c2a4f3b91d0
Revises: 1d3e9a7b4c2f
Create Date: 2026-05-07 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "8c2a4f3b91d0"
down_revision = "1d3e9a7b4c2f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("storage_bindings", sa.Column("name", sa.Text(), nullable=True))
    op.execute("UPDATE storage_bindings SET name = id WHERE name IS NULL")
    op.alter_column("storage_bindings", "name", existing_type=sa.Text(), nullable=False)
    op.create_check_constraint(
        "ck_storage_bindings_name_non_empty",
        "storage_bindings",
        "name <> ''",
    )
    op.create_unique_constraint(
        "uq_storage_bindings_organization_id_name",
        "storage_bindings",
        ["organization_id", "name"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_storage_bindings_organization_id_name",
        "storage_bindings",
        type_="unique",
    )
    op.drop_constraint(
        "ck_storage_bindings_name_non_empty",
        "storage_bindings",
        type_="check",
    )
    op.drop_column("storage_bindings", "name")
