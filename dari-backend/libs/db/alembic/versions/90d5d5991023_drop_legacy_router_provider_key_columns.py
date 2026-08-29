"""drop legacy router provider key columns"""

import sqlalchemy as sa
from alembic import op

revision = "90d5d5991023"
down_revision = "2a3122419286"
branch_labels = None
depends_on = None

_ROUTER_DIAGNOSTICS_COLUMNS = """
    id,
    organization_id,
    name,
    is_default,
    provider_names,
    routing_strategy,
    custom_config_json,
    model_thinking_levels,
    model_output_token_overrides,
    speculative_routing,
    primary_retries,
    model_fallback_enabled,
    fallback_requires_different_provider,
    personal_oauth_enabled,
    personal_oauth_fallback_enabled,
    eval_score_imputation,
    zdr,
    created_by_user_id,
    created_at,
    updated_at,
    deleted_at
"""

_LEGACY_ROUTER_DIAGNOSTICS_COLUMNS = """
    id,
    organization_id,
    name,
    is_default,
    provider_names,
    provider_keys_kms_key_name,
    routing_strategy,
    custom_config_json,
    model_thinking_levels,
    model_output_token_overrides,
    speculative_routing,
    primary_retries,
    model_fallback_enabled,
    fallback_requires_different_provider,
    personal_oauth_enabled,
    personal_oauth_fallback_enabled,
    eval_score_imputation,
    zdr,
    created_by_user_id,
    created_at,
    updated_at,
    deleted_at
"""


def _replace_router_diagnostics_view(columns: str) -> None:
    op.execute("DROP VIEW IF EXISTS diagnostics.model_routers")
    op.execute(
        "CREATE VIEW diagnostics.model_routers "
        "WITH (security_barrier = true) AS "
        f"SELECT {columns} FROM public.model_routers"
    )
    op.execute(
        "GRANT SELECT ON diagnostics.model_routers "
        "TO agent_host_human_diagnostics_reader"
    )


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        """
        INSERT INTO public.model_router_provider_credential_bindings (
            router_id,
            provider,
            source,
            credential_id,
            created_at,
            updated_at
        )
        SELECT DISTINCT
            router.id,
            enabled.provider,
            'managed',
            NULL,
            now(),
            now()
        FROM public.model_routers AS router
        JOIN public.model_router_enabled_models AS enabled
            ON enabled.router_id = router.id
        LEFT JOIN public.model_router_provider_credential_bindings AS binding
            ON binding.router_id = router.id
            AND binding.provider = enabled.provider
        LEFT JOIN public.routing_model_catalog_entries AS custom_model
            ON custom_model.organization_id = router.organization_id
            AND custom_model.id = enabled.model_id
            AND custom_model.provider = enabled.provider
            AND custom_model.credential_id IS NOT NULL
        WHERE router.deleted_at IS NULL
            AND binding.router_id IS NULL
            AND router.provider_keys_ciphertext IS NULL
            AND custom_model.catalog_entry_id IS NULL
        ON CONFLICT (router_id, provider) DO NOTHING
        """
    )
    op.execute(
        """
        DO $migration$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM public.model_routers AS router
                JOIN public.model_router_enabled_models AS enabled
                    ON enabled.router_id = router.id
                LEFT JOIN public.model_router_provider_credential_bindings AS binding
                    ON binding.router_id = router.id
                    AND binding.provider = enabled.provider
                LEFT JOIN public.routing_model_catalog_entries AS custom_model
                    ON custom_model.organization_id = router.organization_id
                    AND custom_model.id = enabled.model_id
                    AND custom_model.provider = enabled.provider
                    AND custom_model.credential_id IS NOT NULL
                WHERE router.deleted_at IS NULL
                    AND binding.router_id IS NULL
                    AND custom_model.catalog_entry_id IS NULL
            ) THEN
                RAISE EXCEPTION
                    'Active router provider credentials have not been fully migrated';
            END IF;
        END
        $migration$;
        """
    )
    _replace_router_diagnostics_view(_ROUTER_DIAGNOSTICS_COLUMNS)
    op.drop_constraint(
        "ck_model_routers_provider_credentials_complete",
        "model_routers",
        type_="check",
    )
    op.drop_column("model_routers", "provider_keys_ciphertext")
    op.drop_column("model_routers", "provider_keys_kms_key_name")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column(
        "model_routers",
        sa.Column("provider_keys_ciphertext", sa.Text(), nullable=True),
    )
    op.add_column(
        "model_routers",
        sa.Column("provider_keys_kms_key_name", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "ck_model_routers_provider_credentials_complete",
        "model_routers",
        "(provider_keys_ciphertext IS NULL) = (provider_keys_kms_key_name IS NULL)",
    )
    _replace_router_diagnostics_view(_LEGACY_ROUTER_DIAGNOSTICS_COLUMNS)
