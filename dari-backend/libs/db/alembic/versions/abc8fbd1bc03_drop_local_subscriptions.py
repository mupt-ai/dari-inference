"""drop local subscriptions (contract)

Contract step for the local_subscriptions table. Since #1327, first released in
v1.0.367 and serving in prod, gateways no longer report their plans, the
routing service no longer writes the table, and nothing reads it: the only
reference left in that release is the unqueried SQLAlchemy mapping, which this
change removes.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "abc8fbd1bc03"
down_revision = "67c18a172764"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # Unread and unwritten since #1327, released in v1.0.367.
    op.drop_index(
        op.f("ix_local_subscriptions_owner_organization"),
        table_name="local_subscriptions",
    )
    op.execute("-- squawk-ignore ban-drop-table")
    op.drop_table("local_subscriptions")


def downgrade() -> None:
    """Revert the migration."""
    op.create_table(
        "local_subscriptions",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("owner_user_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("gateway_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("gateway_name", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("local_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("provider", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("label", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("account_email", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("account_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("plan", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "connected_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "last_used_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "unavailable_until",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("unavailable_reason", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "model_holds",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "usage",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_local_subscriptions_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_local_subscriptions_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("local_subscriptions_pkey")),
        sa.UniqueConstraint(
            "gateway_id",
            "local_id",
            name=op.f("uq_local_subscriptions_gateway_local_id"),
        ),
    )
    op.create_index(
        op.f("ix_local_subscriptions_owner_organization"),
        "local_subscriptions",
        ["owner_user_id", "organization_id"],
        unique=False,
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON public.local_subscriptions "
        "TO routing_service_writer"
    )
