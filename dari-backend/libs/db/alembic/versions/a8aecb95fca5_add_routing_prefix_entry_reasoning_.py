"""add routing prefix entry reasoning bucket"""

from alembic import op
import sqlalchemy as sa

revision = "a8aecb95fca5"
down_revision = "4ca9550feec8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("reasoning_bucket", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_prefix_entries", "reasoning_bucket")
