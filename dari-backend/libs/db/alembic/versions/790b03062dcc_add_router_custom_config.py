"""add router custom config"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "790b03062dcc"
down_revision = "4e52626875b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "custom_config_json",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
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


def downgrade() -> None:
    """Revert the migration."""
    # Custom routers cannot exist below this revision; convert them to the
    # default strategy so the narrower check constraint can be recreated.
    op.execute(
        "UPDATE model_routers SET routing_strategy = 'slm' "
        "WHERE routing_strategy = 'custom'"
    )
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('slm', 'heuristic')",
    )
    op.drop_column("model_routers", "custom_config_json")
