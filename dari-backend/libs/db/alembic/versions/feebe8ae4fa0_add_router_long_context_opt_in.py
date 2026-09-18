"""add router long context opt in"""

from alembic import op
import sqlalchemy as sa

revision = "feebe8ae4fa0"
down_revision = "f61f14bcba35"
branch_labels = None
depends_on = None

def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "allow_long_context",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("model_routers", "allow_long_context")
