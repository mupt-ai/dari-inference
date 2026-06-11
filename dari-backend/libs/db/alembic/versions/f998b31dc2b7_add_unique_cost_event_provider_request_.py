"""add unique cost event provider request idempotency index"""

import sqlalchemy as sa
from alembic import op

revision = "f998b31dc2b7"
down_revision = "cfd1060487c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_index(
        "uq_cost_events_org_kind_provider_request_id",
        "cost_events",
        ["organization_id", "event_kind", "provider_request_id"],
        unique=True,
        postgresql_where=sa.text("provider_request_id IS NOT NULL"),
        sqlite_where=sa.text("provider_request_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "uq_cost_events_org_kind_provider_request_id",
        table_name="cost_events",
        postgresql_where=sa.text("provider_request_id IS NOT NULL"),
        sqlite_where=sa.text("provider_request_id IS NOT NULL"),
    )
