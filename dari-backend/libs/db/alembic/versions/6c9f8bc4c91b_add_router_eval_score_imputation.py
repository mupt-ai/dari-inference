"""add router eval score imputation"""

from alembic import op
import sqlalchemy as sa

revision = "6c9f8bc4c91b"
down_revision = "7fa3678671a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "eval_score_imputation",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_column("model_routers", "eval_score_imputation")
