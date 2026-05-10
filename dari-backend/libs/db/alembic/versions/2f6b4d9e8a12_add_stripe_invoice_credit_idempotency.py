"""add stripe invoice credit idempotency

Revision ID: 2f6b4d9e8a12
Revises: ac5bc6bbe81b
Create Date: 2026-05-08 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "2f6b4d9e8a12"
down_revision = "ac5bc6bbe81b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_organization_credit_grants_stripe_invoice",
        "organization_credit_grants",
        ["source_type", "source_id"],
        unique=True,
        postgresql_where=sa.text("source_type = 'stripe_invoice'"),
        sqlite_where=sa.text("source_type = 'stripe_invoice'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_organization_credit_grants_stripe_invoice",
        table_name="organization_credit_grants",
    )
