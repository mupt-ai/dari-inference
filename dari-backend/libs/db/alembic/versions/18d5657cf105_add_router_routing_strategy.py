"""add router routing strategy"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "18d5657cf105"
down_revision = "8f4a2d9c6b31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "routing_strategy",
            sa.Text(),
            server_default="slm",
            nullable=False,
        ),
    )
    op.add_column(
        "model_routers",
        sa.Column(
            "heuristic_config_json",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('slm', 'heuristic')",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.drop_column("model_routers", "heuristic_config_json")
    op.drop_column("model_routers", "routing_strategy")
