"""add link device plan last used"""

from alembic import op
import sqlalchemy as sa

revision = "1174bcd8a95d"
down_revision = "a6c512e5bddd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "link_device_plans",
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("link_device_plans", "last_used_at")
