"""add agent webhooks

Revision ID: f27b1d0a9c3e
Revises: 5d4a8b7c9e10
Create Date: 2026-05-04 00:00:00.000000

"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f27b1d0a9c3e"
down_revision = "5d4a8b7c9e10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_webhooks",
        sa.Column("agent_id", sa.Text(), nullable=False),
        sa.Column("webhook_url", sa.Text(), nullable=False),
        sa.Column("signing_secret_ciphertext", sa.Text(), nullable=False),
        sa.Column("signing_secret_key_name", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name="fk_agent_webhooks_agent_id_agents",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("agent_id"),
    )


def downgrade() -> None:
    op.drop_table("agent_webhooks")
