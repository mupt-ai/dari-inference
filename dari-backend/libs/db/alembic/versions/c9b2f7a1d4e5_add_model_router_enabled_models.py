"""add model router enabled model links

Revision ID: c9b2f7a1d4e5
Revises: 8d6a9b4c1f2e
Create Date: 2026-06-14 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c9b2f7a1d4e5"
down_revision = "8d6a9b4c1f2e"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "model_router_enabled_models",
        sa.Column("router_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["routing_model_catalog_entries.id"],
            name="fk_router_enabled_models_model_id_catalog",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["router_id"],
            ["model_routers.id"],
            name="fk_model_router_enabled_models_router_id_model_routers",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("router_id", "model_id"),
        sa.UniqueConstraint(
            "router_id",
            "row_index",
            name="uq_model_router_enabled_models_router_id_row_index",
        ),
    )
    op.create_index(
        "ix_model_router_enabled_models_model_id",
        "model_router_enabled_models",
        ["model_id"],
    )

    op.execute(
        """
        INSERT INTO model_router_enabled_models (router_id, model_id, row_index)
        SELECT router.id, model.model_id, model.ordinal - 1
        FROM model_routers AS router
        CROSS JOIN LATERAL jsonb_array_elements_text(router.enabled_models::jsonb)
            WITH ORDINALITY AS model(model_id, ordinal)
        JOIN routing_model_catalog_entries AS catalog ON catalog.id = model.model_id
        ON CONFLICT (router_id, model_id) DO NOTHING
        """
    )
    op.drop_column("model_routers", "enabled_models")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "enabled_models",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.execute(
        """
        UPDATE model_routers
        SET enabled_models = COALESCE(
            (
                SELECT jsonb_agg(link.model_id ORDER BY link.row_index)
                FROM model_router_enabled_models AS link
                WHERE link.router_id = model_routers.id
            ),
            '[]'::jsonb
        )
        """
    )
    op.alter_column("model_routers", "enabled_models", server_default=None)
    op.drop_index(
        "ix_model_router_enabled_models_model_id",
        table_name="model_router_enabled_models",
    )
    op.drop_table("model_router_enabled_models")
