"""routing leases for link grants"""

from alembic import op

revision = "350082fd4beb"
down_revision = "185607f7111a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint(
        op.f("fk_routing_leases_router_id_model_routers"),
        "routing_leases",
        type_="foreignkey",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        "DELETE FROM routing_leases WHERE router_id NOT IN (SELECT id FROM model_routers)"
    )
    op.create_foreign_key(
        op.f("fk_routing_leases_router_id_model_routers"),
        "routing_leases",
        "model_routers",
        ["router_id"],
        ["id"],
        ondelete="CASCADE",
    )
