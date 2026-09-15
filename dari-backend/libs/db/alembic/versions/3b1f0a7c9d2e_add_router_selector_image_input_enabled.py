"""add router selector image input enabled"""

import sqlalchemy as sa
from alembic import op

revision = "3b1f0a7c9d2e"
down_revision = "0e75f6c6f8b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "selector_image_input_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("model_routers", "selector_image_input_enabled")
