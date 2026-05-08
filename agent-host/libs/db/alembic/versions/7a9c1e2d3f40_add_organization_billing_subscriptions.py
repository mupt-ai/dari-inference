"""add organization billing subscriptions

Revision ID: 7a9c1e2d3f40
Revises: 2f6b4d9e8a12
Create Date: 2026-05-08 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "7a9c1e2d3f40"
down_revision = "2f6b4d9e8a12"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "organization_billing_subscriptions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("provider_subscription_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "cancel_at_period_end",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "provider <> ''",
            name="ck_organization_billing_subscriptions_provider_non_empty",
        ),
        sa.CheckConstraint(
            "provider_subscription_id <> ''",
            name="ck_org_billing_subs_provider_sub_id_non_empty",
        ),
        sa.CheckConstraint(
            "status <> ''",
            name="ck_organization_billing_subscriptions_status_non_empty",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_org_billing_subs_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider",
            "provider_subscription_id",
            name="uq_organization_billing_subscriptions_provider_subscription_id",
        ),
    )
    op.create_index(
        op.f("ix_organization_billing_subscriptions_organization_id"),
        "organization_billing_subscriptions",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_organization_billing_subscriptions_organization_id_status",
        "organization_billing_subscriptions",
        ["organization_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_organization_billing_subscriptions_organization_id_status",
        table_name="organization_billing_subscriptions",
    )
    op.drop_index(
        op.f("ix_organization_billing_subscriptions_organization_id"),
        table_name="organization_billing_subscriptions",
    )
    op.drop_table("organization_billing_subscriptions")
