"""add publish_lease_expires_at to source_snapshots"""

from alembic import op
import sqlalchemy as sa

revision = "9a1e4f2c7b88"
down_revision = "d029362eb71a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "source_snapshots",
        sa.Column(
            "publish_lease_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("source_snapshots", "publish_lease_expires_at")
