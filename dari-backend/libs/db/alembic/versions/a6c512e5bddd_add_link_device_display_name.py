"""add link device display name"""

from alembic import op
import sqlalchemy as sa

revision = "a6c512e5bddd"
down_revision = "fdeea3f8dc40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column("link_devices", sa.Column("display_name", sa.Text(), nullable=True))


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("link_devices", "display_name")
