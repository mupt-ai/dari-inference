"""soft delete organizations"""

from alembic import op
import sqlalchemy as sa

revision = "c5a1f22e7a41"
down_revision = "9a1e4f2c7b88"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "organizations",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("organizations", "deleted_at")
