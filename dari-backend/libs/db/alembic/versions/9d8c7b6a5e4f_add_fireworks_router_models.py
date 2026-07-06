"""add fireworks router models

Revision ID: 9d8c7b6a5e4f
Revises: efc917154188
Create Date: 2026-06-30 00:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9d8c7b6a5e4f"
down_revision = "efc917154188"
branch_labels = None
depends_on = None

_FIREWORKS_MODELS = [
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
        "fireworks",
        "Fireworks",
        "DeepSeek V4 Pro",
        "accounts/fireworks/models/deepseek-v4-pro",
        "https://api.fireworks.ai/inference/v1",
        "openai-completions",
        131000,
        1.74,
        3.48,
    ),
    (
        "fireworks/deepseek-ai/DeepSeek-V4-Flash",
        "fireworks",
        "Fireworks",
        "DeepSeek V4 Flash",
        "accounts/fireworks/models/deepseek-v4-flash",
        "https://api.fireworks.ai/inference/v1",
        "openai-completions",
        131000,
        0.14,
        0.28,
    ),
    (
        "fireworks/zai-org/GLM-5.2",
        "fireworks",
        "Fireworks",
        "GLM 5.2",
        "accounts/fireworks/models/glm-5p2",
        "https://api.fireworks.ai/inference/v1",
        "openai-completions",
        131000,
        1.4,
        4.4,
    ),
    (
        "fireworks/nvidia/Nemotron-120B-A12B",
        "fireworks",
        "Fireworks",
        "Nemotron Super",
        "accounts/fireworks/models/nemotron-120b-a12b",
        "https://api.fireworks.ai/inference/v1",
        "openai-completions",
        202000,
        0.3,
        0.75,
    ),
]

_BASETEN_TO_FIREWORKS_MODELS = [
    (
        "baseten/deepseek-ai/DeepSeek-V4-Pro",
        "fireworks/deepseek-ai/DeepSeek-V4-Pro",
    ),
    ("baseten/zai-org/GLM-5.2", "fireworks/zai-org/GLM-5.2"),
    (
        "baseten/nvidia/Nemotron-120B-A12B",
        "fireworks/nvidia/Nemotron-120B-A12B",
    ),
]


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("provider_label", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("native_model_id", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("base_url", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("api", sa.Text(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column("context_window", sa.Integer(), nullable=True),
    )
    op.add_column(
        "routing_model_catalog_entries",
        sa.Column(
            "supports_managed_key",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
    )

    _upsert_fireworks_models()
    _rewrite_baseten_eval_scores()
    _delete_baseten_prefix_entries()
    _drop_baseten_router_configurations()


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        "DELETE FROM routing_model_catalog_entries WHERE provider = 'fireworks' OR id LIKE 'fireworks/%'"
    )
    op.drop_column("routing_model_catalog_entries", "supports_managed_key")
    op.drop_column("routing_model_catalog_entries", "context_window")
    op.drop_column("routing_model_catalog_entries", "api")
    op.drop_column("routing_model_catalog_entries", "base_url")
    op.drop_column("routing_model_catalog_entries", "native_model_id")
    op.drop_column("routing_model_catalog_entries", "provider_label")


def _upsert_fireworks_models() -> None:
    values = _model_values_clause(_FIREWORKS_MODELS)
    op.execute(
        f"""
        INSERT INTO routing_model_catalog_entries (
            id,
            provider,
            provider_label,
            display_name,
            native_model_id,
            base_url,
            api,
            context_window,
            supports_managed_key,
            input_cost_per_mtok,
            output_cost_per_mtok
        )
        VALUES {values}
        ON CONFLICT (id) DO UPDATE SET
            provider = EXCLUDED.provider,
            provider_label = EXCLUDED.provider_label,
            display_name = EXCLUDED.display_name,
            native_model_id = EXCLUDED.native_model_id,
            base_url = EXCLUDED.base_url,
            api = EXCLUDED.api,
            context_window = EXCLUDED.context_window,
            supports_managed_key = EXCLUDED.supports_managed_key,
            input_cost_per_mtok = EXCLUDED.input_cost_per_mtok,
            output_cost_per_mtok = EXCLUDED.output_cost_per_mtok,
            updated_at = now()
        """
    )


def _rewrite_baseten_eval_scores() -> None:
    values = _model_rewrite_values_clause(_BASETEN_TO_FIREWORKS_MODELS)
    op.execute(
        f"""
        DELETE FROM eval_scores AS score
        USING (VALUES {values}) AS mapped(source_id, target_id)
        WHERE score.model_id = mapped.source_id
          AND EXISTS (
            SELECT 1
            FROM eval_scores AS existing
            WHERE existing.eval_id = score.eval_id
              AND existing.model_id = mapped.target_id
          )
        """
    )
    op.execute(
        f"""
        UPDATE eval_scores AS score
        SET model_id = mapped.target_id
        FROM (VALUES {values}) AS mapped(source_id, target_id)
        WHERE score.model_id = mapped.source_id
        """
    )


def _delete_baseten_prefix_entries() -> None:
    op.execute("DELETE FROM routing_prefix_entries WHERE model LIKE 'baseten/%'")


def _drop_baseten_router_configurations() -> None:
    op.execute(
        """
        UPDATE model_routers AS router
        SET deleted_at = now(),
            updated_at = now()
        WHERE router.deleted_at IS NULL
          AND EXISTS (
            SELECT 1
            FROM model_router_enabled_models AS enabled
            WHERE enabled.router_id = router.id
              AND enabled.model_id LIKE 'baseten/%'
          )
        """
    )
    op.execute(
        "DELETE FROM model_router_enabled_models WHERE model_id LIKE 'baseten/%'"
    )
    op.execute(
        "DELETE FROM routing_model_catalog_entries WHERE provider = 'baseten' OR id LIKE 'baseten/%'"
    )


def _model_values_clause(
    models: list[tuple[str, str, str, str, str, str, str, int, float, float]],
) -> str:
    return ", ".join(
        "("
        f"{_sql_literal(model_id)}, "
        f"{_sql_literal(provider)}, "
        f"{_sql_literal(provider_label)}, "
        f"{_sql_literal(display_name)}, "
        f"{_sql_literal(native_model_id)}, "
        f"{_sql_literal(base_url)}, "
        f"{_sql_literal(api)}, "
        f"{context_window}, "
        "true, "
        f"{input_cost}, "
        f"{output_cost}"
        ")"
        for (
            model_id,
            provider,
            provider_label,
            display_name,
            native_model_id,
            base_url,
            api,
            context_window,
            input_cost,
            output_cost,
        ) in models
    )


def _model_rewrite_values_clause(models: list[tuple[str, str]]) -> str:
    return ", ".join(
        f"({_sql_literal(source_id)}, {_sql_literal(target_id)})"
        for source_id, target_id in models
    )


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
