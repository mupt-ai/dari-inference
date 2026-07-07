"""add custom model credential refs

Revision ID: a3f4c9d8e7b1
Revises: 72bd5a1f2f1c
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a3f4c9d8e7b1"
down_revision = "72bd5a1f2f1c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("credential_id", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_routing_model_catalog_entries_credential_id",
        "routing_model_catalog_entries",
        ["credential_id"],
    )
    op.create_foreign_key(
        "fk_routing_model_catalog_entries_credential_id_org_credentials",
        "routing_model_catalog_entries",
        "organization_credentials",
        ["credential_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "fk_routing_model_catalog_entries_credential_id_org_credentials",
        "routing_model_catalog_entries",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_routing_model_catalog_entries_credential_id",
        table_name="routing_model_catalog_entries",
    )
    op.drop_column("routing_model_catalog_entries", "credential_id")
