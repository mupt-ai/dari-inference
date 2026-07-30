"""add pending lease decided-at depth fence"""

from alembic import op
import sqlalchemy as sa

revision = "c4a8e02d7f13"
down_revision = "b7d94f01ce62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_decided_at_depth", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_prefix_entries", "pending_lease_decided_at_depth")
