"""add org-scoped router model catalog entries

Revision ID: 72bd5a1f2f1c
Revises: 451c145aaa05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "72bd5a1f2f1c"
down_revision = "451c145aaa05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("catalog_entry_id", sa.Text(), nullable=True),
    )
    op.execute("UPDATE routing_model_catalog_entries SET catalog_entry_id = id")
    op.drop_constraint(
        "fk_router_enabled_models_model_id_catalog",
        "model_router_enabled_models",
        type_="foreignkey",
    )
    op.drop_constraint(
        "routing_model_catalog_entries_pkey",
        "routing_model_catalog_entries",
        type_="primary",
    )
    op.create_primary_key(
        "pk_routing_model_catalog_entries",
        "routing_model_catalog_entries",
        ["catalog_entry_id"],
    )
    op.alter_column("routing_model_catalog_entries", "catalog_entry_id", nullable=False)
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("organization_id", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_routing_model_catalog_entries_organization_id",
        "routing_model_catalog_entries",
        ["organization_id"],
    )
    op.create_foreign_key(
        "fk_routing_model_catalog_entries_organization_id_organizations",
        "routing_model_catalog_entries",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "uq_routing_model_catalog_entries_global_id",
        "routing_model_catalog_entries",
        ["id"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NULL"),
        sqlite_where=sa.text("organization_id IS NULL"),
    )
    op.create_unique_constraint(
        "uq_routing_model_catalog_entries_organization_id_id",
        "routing_model_catalog_entries",
        ["organization_id", "id"],
    )


def downgrade() -> None:
    """Revert the migration."""
    # Org-scoped custom entries did not exist before this revision and can share
    # ids across organizations, which the restored single-column primary key
    # and enabled-models foreign key cannot represent.
    op.execute(
        "DELETE FROM routing_model_catalog_entries WHERE organization_id IS NOT NULL"
    )
    op.execute(
        """
        DELETE FROM model_router_enabled_models
        WHERE model_id NOT IN (SELECT id FROM routing_model_catalog_entries)
        """
    )
    op.drop_constraint(
        "uq_routing_model_catalog_entries_organization_id_id",
        "routing_model_catalog_entries",
        type_="unique",
    )
    op.drop_index(
        "uq_routing_model_catalog_entries_global_id",
        table_name="routing_model_catalog_entries",
    )
    op.drop_constraint(
        "fk_routing_model_catalog_entries_organization_id_organizations",
        "routing_model_catalog_entries",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_routing_model_catalog_entries_organization_id",
        table_name="routing_model_catalog_entries",
    )
    op.drop_constraint(
        "pk_routing_model_catalog_entries",
        "routing_model_catalog_entries",
        type_="primary",
    )
    op.create_primary_key(
        "routing_model_catalog_entries_pkey",
        "routing_model_catalog_entries",
        ["id"],
    )
    op.create_foreign_key(
        "fk_router_enabled_models_model_id_catalog",
        "model_router_enabled_models",
        "routing_model_catalog_entries",
        ["model_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_column("routing_model_catalog_entries", "organization_id")
    op.drop_column("routing_model_catalog_entries", "catalog_entry_id")
