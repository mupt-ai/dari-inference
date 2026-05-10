"""add credit grant source idempotency

Revision ID: 1d3e9a7b4c2f
Revises: 8dd89dbf5d2c
Create Date: 2026-05-05 10:05:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "1d3e9a7b4c2f"
down_revision = "8dd89dbf5d2c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_organization_credit_grants_stripe_checkout_session",
        "organization_credit_grants",
        ["source_type", "source_id"],
        unique=True,
        postgresql_where=sa.text("source_type = 'stripe_checkout_session'"),
        sqlite_where=sa.text("source_type = 'stripe_checkout_session'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_organization_credit_grants_stripe_checkout_session",
        table_name="organization_credit_grants",
    )
