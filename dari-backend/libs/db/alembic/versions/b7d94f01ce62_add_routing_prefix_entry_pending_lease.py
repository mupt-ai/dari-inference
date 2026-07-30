"""add routing prefix entry pending lease"""

from alembic import op
import sqlalchemy as sa

revision = "b7d94f01ce62"
down_revision = "f3e1a9c27d55"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_model", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_reasoning_effort", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_turns", sa.Integer(), nullable=True),
    )
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_reason", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_prefix_entries", "pending_lease_reason")
    op.drop_column("routing_prefix_entries", "pending_lease_turns")
    op.drop_column("routing_prefix_entries", "pending_lease_reasoning_effort")
    op.drop_column("routing_prefix_entries", "pending_lease_model")
