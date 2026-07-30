"""add routing prefix entry lease turns remaining"""

from alembic import op
import sqlalchemy as sa

revision = "f3e1a9c27d55"
down_revision = "d13eeb7de4b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("lease_turns_remaining", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_prefix_entries", "lease_turns_remaining")
