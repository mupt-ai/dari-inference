"""allow personal subscriptions without the pro plan

Revision ID: daa25aa6b099
Revises: 6b1e2f0c9a47
Create Date: 2026-09-09 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "daa25aa6b099"
down_revision = "6b1e2f0c9a47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "organizations",
        sa.Column(
            "personal_subscriptions_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("organizations", "personal_subscriptions_enabled")
