"""Add cost events managed cost index"""

import sqlalchemy as sa
from alembic import op

revision = "c249f15b43a9"
down_revision = "c57e06c8e98b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_index(
        "ix_cost_events_organization_id_managed_cost",
        "cost_events",
        ["organization_id"],
        unique=False,
        postgresql_include=["total_cost_usd"],
        postgresql_where=sa.text("managed"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "ix_cost_events_organization_id_managed_cost",
        table_name="cost_events",
        postgresql_include=["total_cost_usd"],
        postgresql_where=sa.text("managed"),
    )
