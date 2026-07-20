"""remove heuristic routing"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "fcbeb129c583"
down_revision = "c070997c9822"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        "UPDATE model_routers "
        "SET routing_strategy = 'slm', speculative_routing = false "
        "WHERE routing_strategy = 'heuristic'"
    )
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('slm', 'custom')",
    )
    op.drop_column("model_routers", "heuristic_config_json")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "heuristic_config_json",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            autoincrement=False,
            nullable=True,
        ),
    )
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('slm', 'heuristic', 'custom')",
    )
