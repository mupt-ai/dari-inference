"""make default router an organization choice

Revision ID: d13eeb7de4b3
Revises: d5b2aa2e1f39
"""

from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa

revision = "d13eeb7de4b3"
down_revision = "d5b2aa2e1f39"
branch_labels = None
depends_on = None

# Frozen snapshot of the initial-router template as of this migration. New
# organizations read the deploy-versioned catalog instead; this only backfills
# organizations that predate the is_default flag and never materialized a
# default router, so it must not drift with later config edits.
BACKFILL_NAME = "Dari Default"
BACKFILL_ENABLED_MODELS = (
    "anthropic/claude-fable-5",
    "openai/gpt-5.6-sol",
    "fireworks/zai-org/GLM-5.2",
    "fireworks/deepseek-ai/DeepSeek-V4-Flash",
)
BACKFILL_PROVIDER_NAMES = ("anthropic", "fireworks", "openai")
BACKFILL_MODEL_THINKING_LEVELS = {
    "anthropic/claude-fable-5": ["medium", "high"],
    "openai/gpt-5.6-sol": ["medium", "high", "xhigh"],
    "fireworks/zai-org/GLM-5.2": ["high"],
    "fireworks/deepseek-ai/DeepSeek-V4-Flash": ["high"],
}
BACKFILL_EVAL_IDS = (
    "evl_public_aa_terminalbench_hard",
    "evl_public_vals_terminal_bench_2_1",
    "evl_public_aa_itbench",
    "evl_public_aa_tau2_telecom",
    "evl_public_aa_scicode",
    "evl_public_vals_live_code_bench",
    "evl_public_vals_swe_bench_verified",
    "evl_public_vals_vibe_code_bench",
    "evl_public_aa_intelligence_index",
    "evl_public_aa_long_context_reasoning",
)


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "model_routers",
        sa.Column(
            "is_default",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.alter_column(
        "model_routers",
        "provider_keys_ciphertext",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.alter_column(
        "model_routers",
        "provider_keys_kms_key_name",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_model_routers_provider_credentials_complete",
        "model_routers",
        "(provider_keys_ciphertext IS NULL) = "
        "(provider_keys_kms_key_name IS NULL)",
    )
    op.execute(
        r"""
        UPDATE model_routers
        SET is_default = TRUE
        WHERE id IN (
            SELECT DISTINCT ON (organization_id) id
            FROM model_routers
            WHERE id LIKE 'rtr\_default\_%' ESCAPE '\'
                AND deleted_at IS NULL
            ORDER BY organization_id, created_at DESC, id ASC
        )
        """
    )
    op.create_index(
        "uq_model_routers_active_default_per_organization",
        "model_routers",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("is_default AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_default = 1 AND deleted_at IS NULL"),
    )
    _backfill_missing_default_routers()


def _backfill_missing_default_routers() -> None:
    enabled_models = ",\n                ".join(
        f"({index}, {_sql_literal(model_id)})"
        for index, model_id in enumerate(BACKFILL_ENABLED_MODELS)
    )
    eval_ids = ",\n            ".join(
        f"({index}, {_sql_literal(eval_id)})"
        for index, eval_id in enumerate(BACKFILL_EVAL_IDS)
    )
    op.execute(
        f"""
        WITH organizations_without_defaults AS (
            SELECT o.id, o.created_by_user_id
            FROM organizations AS o
            WHERE o.deleted_at IS NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM model_routers AS existing
                  WHERE existing.organization_id = o.id
                    AND existing.is_default
                    AND existing.deleted_at IS NULL
              )
        ),
        inserted_routers AS (
            INSERT INTO model_routers (
                id,
                organization_id,
                name,
                is_default,
                provider_names,
                provider_keys_ciphertext,
                provider_keys_kms_key_name,
                routing_strategy,
                custom_config_json,
                model_thinking_levels,
                speculative_routing,
                primary_retries,
                model_fallback_enabled,
                fallback_requires_different_provider,
                personal_oauth_enabled,
                personal_oauth_fallback_enabled,
                zdr,
                created_by_user_id,
                created_at,
                updated_at,
                deleted_at
            )
            SELECT
                'rtr_' || md5(random()::text || clock_timestamp()::text || org.id),
                org.id,
                {_sql_literal(BACKFILL_NAME)},
                TRUE,
                {_sql_literal(json.dumps(BACKFILL_PROVIDER_NAMES))},
                NULL,
                NULL,
                'slm',
                NULL,
                {_sql_literal(json.dumps(BACKFILL_MODEL_THINKING_LEVELS))},
                TRUE,
                1,
                FALSE,
                TRUE,
                TRUE,
                TRUE,
                FALSE,
                org.created_by_user_id,
                NOW(),
                NOW(),
                NULL
            FROM organizations_without_defaults AS org
            RETURNING id
        ),
        inserted_models AS (
            INSERT INTO model_router_enabled_models (
                router_id,
                model_id,
                row_index,
                fast_mode
            )
            SELECT router.id, model.model_id, model.row_index, FALSE
            FROM inserted_routers AS router
            CROSS JOIN (
                VALUES
                {enabled_models}
            ) AS model(row_index, model_id)
            RETURNING router_id
        )
        INSERT INTO model_router_eval_imports (
            router_id,
            eval_id,
            row_index,
            created_at
        )
        SELECT router.id, configured.eval_id, configured.row_index, NOW()
        FROM inserted_routers AS router
        CROSS JOIN (
            VALUES
            {eval_ids}
        ) AS configured(row_index, eval_id)
        JOIN evals AS synced
          ON synced.id = configured.eval_id
         AND synced.organization_id IS NULL
         AND synced.deleted_at IS NULL
        """
    )


def _sql_literal(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "uq_model_routers_active_default_per_organization",
        table_name="model_routers",
        postgresql_where=sa.text("is_default AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_default = 1 AND deleted_at IS NULL"),
    )
    op.drop_constraint(
        "ck_model_routers_provider_credentials_complete",
        "model_routers",
        type_="check",
    )
    # Routers created under this schema can use managed credentials without an
    # encrypted payload. The old application recreates its legacy default on
    # first use, so remove those rows before restoring the old NOT NULL shape.
    op.execute(
        """
        DELETE FROM model_routers
        WHERE provider_keys_ciphertext IS NULL
          AND provider_keys_kms_key_name IS NULL
        """
    )
    op.alter_column(
        "model_routers",
        "provider_keys_kms_key_name",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.alter_column(
        "model_routers",
        "provider_keys_ciphertext",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.drop_column("model_routers", "is_default")
