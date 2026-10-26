"""drop legacy router subscription columns

Contract step for the per-provider subscription change. Released in v1.0.262:
no revision that is serving reads or writes these columns. v1.0.261 and
earlier still map personal_oauth_* and subscription_fallback_models; that is
why this must not ship in the same release as b5f333cd1a82.

routing_selector has no reader since the Jev selector was removed in
v1.0.252. It is dropped here because it lives on the same table and has no
mapping in any released revision.

Revision ID: 61275a5aeb5b
Revises: b5f333cd1a82
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "61275a5aeb5b"
down_revision = "b5f333cd1a82"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # v1.0.262 stopped mapping and reading these columns; this contract step
    # runs only after that release is serving in prod.
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "routing_selector")
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "subscription_fallback_models")
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "personal_oauth_fallback_enabled")
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "personal_oauth_enabled")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "personal_oauth_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "model_routers",
        sa.Column(
            "personal_oauth_fallback_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "model_routers",
        sa.Column(
            "subscription_fallback_models",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "model_routers",
        sa.Column(
            "routing_selector",
            sa.Text(),
            server_default="dari",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_model_routers_routing_selector_values",
        "model_routers",
        "routing_selector in ('dari', 'jev')",
    )
