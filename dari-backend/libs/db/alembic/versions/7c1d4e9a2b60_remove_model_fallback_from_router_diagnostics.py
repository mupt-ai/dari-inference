"""remove model fallback from router diagnostics view"""

from alembic import op

revision = "7c1d4e9a2b60"
down_revision = "3ff42aeb38aa"
branch_labels = None
depends_on = None

# The router-wide model fallback switches leave the diagnostics view now. The
# columns themselves stay until the release after this one drops them, so the
# previous revision can keep selecting and writing them.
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
    eval_score_imputation,
    zdr,
    created_by_user_id,
    created_at,
    updated_at,
    deleted_at
"""

_PREVIOUS_ROUTER_DIAGNOSTICS_COLUMNS = """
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
    _replace_router_diagnostics_view(_ROUTER_DIAGNOSTICS_COLUMNS)


def downgrade() -> None:
    """Revert the migration."""
    _replace_router_diagnostics_view(_PREVIOUS_ROUTER_DIAGNOSTICS_COLUMNS)
