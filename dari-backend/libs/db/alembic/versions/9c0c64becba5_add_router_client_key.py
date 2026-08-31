"""Add router client key.

Revision ID: 9c0c64becba5
Revises: 90d5d5991023
"""

from alembic import op
import sqlalchemy as sa


revision = "9c0c64becba5"
down_revision = "90d5d5991023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column("client_key", sa.Text(), nullable=True),
    )
    op.create_index(
        "uq_model_routers_active_client_key_per_organization",
        "model_routers",
        ["organization_id", "client_key"],
        unique=True,
        postgresql_where=sa.text("client_key IS NOT NULL AND deleted_at IS NULL"),
        sqlite_where=sa.text("client_key IS NOT NULL AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "uq_model_routers_active_client_key_per_organization",
        table_name="model_routers",
        postgresql_where=sa.text("client_key IS NOT NULL AND deleted_at IS NULL"),
        sqlite_where=sa.text("client_key IS NOT NULL AND deleted_at IS NULL"),
    )
    op.drop_column("model_routers", "client_key")
