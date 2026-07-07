"""add cached pricing columns to routing model catalog

Revision ID: 451c145aaa05
Revises: 9d8c7b6a5e4f
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "451c145aaa05"
down_revision = "9d8c7b6a5e4f"
branch_labels = None
depends_on = None

# Cached prompt rates for the global default catalog. NULL cached_input means
# the provider publishes no cached rate and cached tokens bill at the input rate.
_CACHED_RATES: list[tuple[str, float | None, float | None]] = [
    ("openai/gpt-5.5-pro", None, None),
    ("openai/gpt-5.5", 0.5, 0),
    ("openai/gpt-4.1-mini", 0.1, 0),
    ("openai/o3", 0.5, 0),
    ("openai/o4-mini", 0.275, 0),
    ("openai/gpt-5.4-mini", 0.075, 0),
    ("openai/gpt-5.4-nano", 0.02, 0),
    ("anthropic/claude-opus-4-8", 0.5, 6.25),
    ("anthropic/claude-sonnet-4-6", 0.3, 3.75),
    ("anthropic/claude-haiku-4-5", 0.1, 1.25),
    ("fireworks/deepseek-ai/DeepSeek-V4-Pro", 0.145, 0),
    ("fireworks/deepseek-ai/DeepSeek-V4-Flash", 0.03, 0),
    ("fireworks/zai-org/GLM-5.2", 0.14, 0),
    ("fireworks/nvidia/Nemotron-120B-A12B", 0.15, 0),
]


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("cached_input_cost_per_mtok", sa.Float(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("cache_write_cost_per_mtok", sa.Float(), nullable=True),
    )
    op.create_check_constraint(
        "ck_routing_model_catalog_entries_cached_input_cost_nonnegative",
        "routing_model_catalog_entries",
        "cached_input_cost_per_mtok IS NULL OR cached_input_cost_per_mtok >= 0",
    )
    op.create_check_constraint(
        "ck_routing_model_catalog_entries_cache_write_cost_nonnegative",
        "routing_model_catalog_entries",
        "cache_write_cost_per_mtok IS NULL OR cache_write_cost_per_mtok >= 0",
    )
    for model_id, cached_input, cache_write in _CACHED_RATES:
        op.execute(
            sa.text(
                """
                UPDATE routing_model_catalog_entries
                SET cached_input_cost_per_mtok = :cached_input,
                    cache_write_cost_per_mtok = :cache_write,
                    updated_at = now()
                WHERE id = :model_id
                """
            ).bindparams(
                model_id=model_id,
                cached_input=cached_input,
                cache_write=cache_write,
            )
        )
    # GLM 5.2 was seeded above the Fireworks list price; correct it.
    op.execute(
        """
        UPDATE routing_model_catalog_entries
        SET input_cost_per_mtok = 1.4,
            output_cost_per_mtok = 4.4,
            updated_at = now()
        WHERE id = 'fireworks/zai-org/GLM-5.2'
        """
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_routing_model_catalog_entries_cache_write_cost_nonnegative",
        "routing_model_catalog_entries",
        type_="check",
    )
    op.drop_constraint(
        "ck_routing_model_catalog_entries_cached_input_cost_nonnegative",
        "routing_model_catalog_entries",
        type_="check",
    )
    op.drop_column("routing_model_catalog_entries", "cache_write_cost_per_mtok")
    op.drop_column("routing_model_catalog_entries", "cached_input_cost_per_mtok")
