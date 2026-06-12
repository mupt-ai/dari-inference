"""replace unique cost event provider request index"""

import sqlalchemy as sa
from alembic import op

revision = "4f32ebac394f"
down_revision = "dbc68e33203d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # The unique index was wrong: sandbox-runtime events legitimately repeat
    # one provider_request_id (the sandbox id) across suspend/resume billing
    # intervals, so uniqueness silently dropped every interval after the
    # first. Only prod ever created it — dev failed on pre-existing interval
    # rows and the creating migration is now deleted — hence if_exists.
    op.drop_index(
        "uq_cost_events_org_kind_provider_request_id",
        table_name="cost_events",
        if_exists=True,
    )
    op.create_index(
        "ix_cost_events_org_kind_provider_request_id",
        "cost_events",
        ["organization_id", "event_kind", "provider_request_id"],
        unique=False,
        postgresql_where=sa.text("provider_request_id IS NOT NULL"),
        sqlite_where=sa.text("provider_request_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "ix_cost_events_org_kind_provider_request_id",
        table_name="cost_events",
    )
    # May fail on databases that hold repeated sandbox-interval rows; that
    # historical state is exactly why the unique index was removed.
    op.create_index(
        "uq_cost_events_org_kind_provider_request_id",
        "cost_events",
        ["organization_id", "event_kind", "provider_request_id"],
        unique=True,
        postgresql_where=sa.text("provider_request_id IS NOT NULL"),
        sqlite_where=sa.text("provider_request_id IS NOT NULL"),
    )
