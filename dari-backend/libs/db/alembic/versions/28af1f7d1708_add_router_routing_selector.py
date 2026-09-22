"""add router routing selector"""

from alembic import op
import sqlalchemy as sa

revision = "28af1f7d1708"
down_revision = "1ed2a95da80f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "routing_selector",
            sa.Text(),
            server_default="dari",
            nullable=False,
        ),
    )
    # Add the constraint without holding a validation scan lock, then validate it.
    op.create_check_constraint(
        "ck_model_routers_routing_selector_values",
        "model_routers",
        "routing_selector in ('dari', 'jev')",
        postgresql_not_valid=True,
    )
    op.execute(
        "ALTER TABLE model_routers "
        "VALIDATE CONSTRAINT ck_model_routers_routing_selector_values"
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_model_routers_routing_selector_values",
        "model_routers",
        type_="check",
    )
    op.drop_column("model_routers", "routing_selector")
