"""drop routing leases

Contract step for the routing_leases table. The model stopped mapping this
table in v1.0.351 (#1295), which is serving in prod. Nothing reads or writes
the table now, so this drop runs only after that release.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "4b512a0403fd"
down_revision = "328806275b6e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # The model stopped mapping this table in v1.0.351 (#1295), which is serving in prod.
    op.drop_index(op.f("ix_routing_leases_expires_at"), table_name="routing_leases")
    op.execute("-- squawk-ignore ban-drop-table")
    op.drop_table("routing_leases")


def downgrade() -> None:
    """Revert the migration."""
    op.create_table(
        "routing_leases",
        sa.Column("router_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("lease_key", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("model", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("reasoning_effort", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("turns_remaining", sa.INTEGER(), autoincrement=False, nullable=False),
        sa.Column(
            "expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "start_turn",
            sa.INTEGER(),
            server_default=sa.text("0"),
            autoincrement=False,
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "router_id", "lease_key", name=op.f("routing_leases_pkey")
        ),
    )
    op.create_index(
        op.f("ix_routing_leases_expires_at"),
        "routing_leases",
        ["expires_at"],
        unique=False,
    )
