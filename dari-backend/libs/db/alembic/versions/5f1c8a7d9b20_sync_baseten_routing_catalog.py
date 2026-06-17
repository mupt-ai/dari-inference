"""sync baseten routing catalog entries

Revision ID: 5f1c8a7d9b20
Revises: c9b2f7a1d4e5
Create Date: 2026-06-16 00:00:00.000000
"""

from __future__ import annotations

from alembic import op

revision = "5f1c8a7d9b20"
down_revision = "c9b2f7a1d4e5"
branch_labels = None
depends_on = None

_BASETEN_MODELS = [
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
    _upsert_models(_BASETEN_MODELS)
    _delete_unsupported_enabled_models()
    _delete_unsupported_catalog_models()


def downgrade() -> None:
    """Revert the migration."""


def _upsert_models(models: list[tuple[str, str, str, float, float]]) -> None:
    values = _model_values_clause(models)
    op.execute(
        f"""
        INSERT INTO routing_model_catalog_entries (
            id,
            provider,
            display_name,
            input_cost_per_mtok,
            output_cost_per_mtok
        )
        VALUES {values}
        ON CONFLICT (id) DO UPDATE SET
            provider = EXCLUDED.provider,
            display_name = EXCLUDED.display_name,
            input_cost_per_mtok = EXCLUDED.input_cost_per_mtok,
            output_cost_per_mtok = EXCLUDED.output_cost_per_mtok,
            updated_at = now()
        """
    )


def _delete_unsupported_enabled_models() -> None:
    op.execute(
        """
        DELETE FROM model_router_enabled_models
        WHERE model_id NOT LIKE 'openai/%'
            AND model_id NOT LIKE 'anthropic/%'
            AND model_id NOT LIKE 'baseten/%'
        """
    )


def _delete_unsupported_catalog_models() -> None:
    op.execute(
        """
        DELETE FROM routing_model_catalog_entries
        WHERE provider NOT IN ('openai', 'anthropic', 'baseten')
            OR (
                id NOT LIKE 'openai/%'
                AND id NOT LIKE 'anthropic/%'
                AND id NOT LIKE 'baseten/%'
            )
        """
    )


def _model_values_clause(models: list[tuple[str, str, str, float, float]]) -> str:
    return ", ".join(
        "("
        f"{_sql_literal(model_id)}, "
        f"{_sql_literal(provider)}, "
        f"{_sql_literal(display_name)}, "
        f"{input_cost}, "
        f"{output_cost}"
        ")"
        for model_id, provider, display_name, input_cost, output_cost in models
    )


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"
