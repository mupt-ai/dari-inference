"""Add pending lease output text to routing prefix entries"""

from alembic import op
import sqlalchemy as sa

revision = "7fa3678671a9"
down_revision = "c4a8e02d7f13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_prefix_entries",
        sa.Column("pending_lease_output_text", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("routing_prefix_entries", "pending_lease_output_text")
