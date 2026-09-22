"""rename routing strategy slm to dari"""

from alembic import op

revision = "1ed2a95da80f"
down_revision = "8f331ca08753"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.execute(
        "UPDATE model_routers "
        "SET routing_strategy = 'dari' "
        "WHERE routing_strategy = 'slm'"
    )
    op.alter_column(
        "model_routers",
        "routing_strategy",
        server_default="dari",
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('dari', 'custom')",
        postgresql_not_valid=True,
    )
    op.execute(
        "ALTER TABLE model_routers "
        "VALIDATE CONSTRAINT ck_model_routers_routing_strategy_values"
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        type_="check",
    )
    op.execute(
        "UPDATE model_routers "
        "SET routing_strategy = 'slm' "
        "WHERE routing_strategy = 'dari'"
    )
    op.alter_column(
        "model_routers",
        "routing_strategy",
        server_default="slm",
    )
    op.create_check_constraint(
        "ck_model_routers_routing_strategy_values",
        "model_routers",
        "routing_strategy in ('slm', 'custom')",
    )
