"""add link billing: each organization's Dari Link Stripe subscription and
any terms a platform admin set for it"""

from alembic import op
import sqlalchemy as sa

revision = "aae32deb4499"
down_revision = "abc8fbd1bc03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "link_billing",
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("stripe_subscription_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column(
            "cancel_at_period_end",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("current_period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("free_users_per_month", sa.Integer(), nullable=True),
        sa.Column(
            "price_per_user_usd", sa.Numeric(precision=12, scale=6), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_link_billing_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("organization_id"),
        sa.UniqueConstraint("stripe_subscription_id"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_table("link_billing")
