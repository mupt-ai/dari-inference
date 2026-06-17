"""add routing model catalog entries

Revision ID: 8d6a9b4c1f2e
Revises: 4f32ebac394f
Create Date: 2026-06-12 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "8d6a9b4c1f2e"
down_revision = "4f32ebac394f"
branch_labels = None
depends_on = None


_DEFAULT_MODELS = [
    ("openai/gpt-5.5-pro", "openai", "gpt-5.5-pro", 30, 180),
    ("openai/gpt-5.5", "openai", "gpt-5.5", 5, 30),
    ("openai/gpt-4.1-mini", "openai", "gpt-4.1-mini", 0.4, 1.6),
    ("openai/o3", "openai", "o3", 2, 8),
    ("openai/o4-mini", "openai", "o4-mini", 1.1, 4.4),
    ("openai/gpt-5.4-mini", "openai", "gpt-5.4-mini", 0.75, 4.5),
    ("openai/gpt-5.4-nano", "openai", "gpt-5.4-nano", 0.2, 1.25),
    ("anthropic/claude-opus-4-8", "anthropic", "claude-opus-4-8", 5, 25),
    ("anthropic/claude-sonnet-4-6", "anthropic", "claude-sonnet-4-6", 3, 15),
    ("anthropic/claude-haiku-4-5", "anthropic", "claude-haiku-4-5", 1, 5),
    (
        "baseten/deepseek-ai/DeepSeek-V4-Pro",
        "baseten",
        "deepseek-ai/DeepSeek-V4-Pro",
        1.74,
        3.48,
    ),
    ("baseten/zai-org/GLM-5.2", "baseten", "zai-org/GLM-5.2", 1.5, 4.5),
    ("baseten/zai-org/GLM-5.1", "baseten", "zai-org/GLM-5.1", 1.3, 4.3),
    (
        "baseten/moonshotai/Kimi-K2.7-Code",
        "baseten",
        "moonshotai/Kimi-K2.7-Code",
        0.95,
        4,
    ),
    ("baseten/moonshotai/Kimi-K2.6", "baseten", "moonshotai/Kimi-K2.6", 0.95, 4),
    (
        "baseten/nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B",
        "baseten",
        "nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B",
        0.6,
        2.4,
    ),
    (
        "baseten/nvidia/Nemotron-120B-A12B",
        "baseten",
        "nvidia/Nemotron-120B-A12B",
        0.3,
        0.75,
    ),
    ("baseten/openai/gpt-oss-120b", "baseten", "openai/gpt-oss-120b", 0.1, 0.5),
]


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "routing_model_catalog_entries",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("input_cost_per_mtok", sa.Float(), nullable=False),
        sa.Column("output_cost_per_mtok", sa.Float(), nullable=False),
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
        sa.CheckConstraint(
            "input_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_input_cost_nonnegative",
        ),
        sa.CheckConstraint(
            "output_cost_per_mtok >= 0",
            name="ck_routing_model_catalog_entries_output_cost_nonnegative",
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    catalog_table = sa.table(
        "routing_model_catalog_entries",
        sa.column("id", sa.Text()),
        sa.column("provider", sa.Text()),
        sa.column("display_name", sa.Text()),
        sa.column("input_cost_per_mtok", sa.Float()),
        sa.column("output_cost_per_mtok", sa.Float()),
    )
    op.bulk_insert(
        catalog_table,
        [
            {
                "id": model_id,
                "provider": provider,
                "display_name": display_name,
                "input_cost_per_mtok": input_cost,
                "output_cost_per_mtok": output_cost,
            }
            for (
                model_id,
                provider,
                display_name,
                input_cost,
                output_cost,
            ) in _DEFAULT_MODELS
        ],
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_table("routing_model_catalog_entries")
