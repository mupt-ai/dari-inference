"""add human diagnostics reader"""

from alembic import op

revision = "75a7a4d167d1"
down_revision = "24fd6164b476"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"
DATABASE_READERS_GROUP = "production-db-readers@mupt.ai"

DIAGNOSTIC_VIEW_COLUMNS = {
    "users": (
        "id",
        "supabase_user_id",
        "email",
        "display_name",
        "trial_email_key",
        "created_at",
    ),
    "organizations": (
        "id",
        "name",
        "slug",
        "created_by_user_id",
        "personal_owner_user_id",
        "created_at",
        "deleted_at",
    ),
    "organization_memberships": (
        "organization_id",
        "user_id",
        "role",
        "created_at",
    ),
    "organization_invitations": (
        "id",
        "organization_id",
        "email",
        "role",
        "invited_by_user_id",
        "created_at",
        "accepted_at",
        "revoked_at",
    ),
    "organization_api_keys": (
        "id",
        "organization_id",
        "label",
        "key_prefix",
        "key_kind",
        "created_by_user_id",
        "created_for_user_id",
        "attributed_to_user_id",
        "device_name",
        "last_used_at",
        "expires_at",
        "key_type",
        "revoked_at",
        "created_at",
    ),
    "routing_model_catalog_entries": (
        "catalog_entry_id",
        "id",
        "organization_id",
        "provider",
        "provider_label",
        "display_name",
        "native_model_id",
        "base_url",
        "credential_id",
        "api",
        "context_window",
        "supported_thinking_levels",
        "supports_managed_key",
        "input_cost_per_mtok",
        "output_cost_per_mtok",
        "cached_input_cost_per_mtok",
        "cache_write_cost_per_mtok",
        "created_at",
        "updated_at",
    ),
    "router_templates": (
        "id",
        "name",
        "description",
        "config_json",
        "created_by_user_id",
        "created_at",
        "updated_at",
        "published_at",
    ),
    "model_routers": (
        "id",
        "organization_id",
        "name",
        "is_default",
        "provider_names",
        "provider_keys_kms_key_name",
        "routing_strategy",
        "custom_config_json",
        "model_thinking_levels",
        "model_output_token_overrides",
        "speculative_routing",
        "primary_retries",
        "model_fallback_enabled",
        "fallback_requires_different_provider",
        "personal_oauth_enabled",
        "personal_oauth_fallback_enabled",
        "eval_score_imputation",
        "zdr",
        "created_by_user_id",
        "created_at",
        "updated_at",
        "deleted_at",
    ),
    "model_router_enabled_models": (
        "router_id",
        "model_id",
        "provider",
        "row_index",
        "fast_mode",
    ),
    "evals": (
        "id",
        "organization_id",
        "name",
        "description",
        "min_score",
        "max_score",
        "created_by_user_id",
        "created_at",
        "updated_at",
        "deleted_at",
    ),
    "eval_scores": (
        "id",
        "eval_id",
        "row_index",
        "model_id",
        "score",
        "notes",
        "metadata_json",
        "created_at",
    ),
    "model_router_eval_imports": (
        "router_id",
        "eval_id",
        "row_index",
        "created_at",
    ),
    "organization_credit_grants": (
        "id",
        "organization_id",
        "amount_usd",
        "grant_kind",
        "source_type",
        "source_id",
        "trial_email_key",
        "note",
        "created_by_user_id",
        "expires_at",
        "created_at",
        "deleted_at",
    ),
    "organization_billing_subscriptions": (
        "id",
        "organization_id",
        "provider",
        "provider_subscription_id",
        "status",
        "cancel_at_period_end",
        "current_period_end",
        "created_at",
        "updated_at",
        "deleted_at",
    ),
    "organization_credentials": (
        "id",
        "organization_id",
        "owner_user_id",
        "scope",
        "name",
        "credential_kind",
        "oauth_provider",
        "kms_key_name",
        "created_by_user_id",
        "updated_by_user_id",
        "created_at",
        "updated_at",
        "last_used_at",
        "deleted_at",
    ),
    "cost_events": (
        "id",
        "organization_id",
        "event_kind",
        "provider",
        "managed",
        "provider_request_id",
        "model",
        "input_tokens",
        "cached_input_tokens",
        "reasoning_tokens",
        "output_tokens",
        "input_cost_usd",
        "cached_input_cost_usd",
        "reasoning_cost_usd",
        "output_cost_usd",
        "total_cost_usd",
        "cpu_count",
        "memory_mb",
        "duration_ms",
        "vcpu_cost_usd",
        "memory_cost_usd",
        "started_at",
        "ended_at",
        "created_at",
        "metadata_json",
    ),
    "routing_prefix_entries": (
        "prefix_hash",
        "loose_prefix_hash",
        "router_id",
        "conversation_id",
        "model",
        "provider",
        "next_model",
        "next_reasoning_effort",
        "message_depth",
        "block_depth",
        "provider_block_depth",
        "prompt_anchor_depth",
        "input_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "prompt_tokens",
        "benchmark_replay_depth",
        "tool_choice_fp",
        "response_format_fp",
        "reasoning_bucket",
        "lease_turns_remaining",
        "pending_lease_model",
        "pending_lease_reasoning_effort",
        "pending_lease_turns",
        "pending_lease_reason",
        "pending_lease_output_text",
        "pending_lease_decided_at_depth",
        "reason",
        "updated_at",
    ),
    "routing_requests": (
        "id",
        "organization_id",
        "router_id",
        "api_key_id",
        "attributed_user_id",
        "request_id",
        "client_request_id",
        "source_protocol",
        "request_kind",
        "conversation_id",
        "conversation_title",
        "prefix_match_depth",
        "prefix_warm_tokens",
        "prefix_hash",
        "stream",
        "zdr",
        "status",
        "error_code",
        "error_message",
        "message_count",
        "has_tools",
        "instructions_present",
        "request_metadata",
        "selected_model",
        "selected_provider",
        "provider_key_source",
        "blob_bucket",
        "request_blob_key",
        "request_blob_format",
        "response_blob_key",
        "selector_prompt_blob_key",
        "selector_output_blob_key",
        "selector_model",
        "selector_candidate_models",
        "selector_evals",
        "selector_cost_estimates",
        "selector_previous_model",
        "selector_reason",
        "selector_input_tokens",
        "selector_cache_read_tokens",
        "selector_cache_write_tokens",
        "selector_output_tokens",
        "selector_input_cost_usd",
        "selector_cache_read_cost_usd",
        "selector_cache_write_cost_usd",
        "selector_output_cost_usd",
        "selector_total_cost_usd",
        "selector_pricing_known",
        "decision_details",
        "provider_stop_reason",
        "provider_input_tokens",
        "provider_cache_read_tokens",
        "provider_cache_write_tokens",
        "provider_output_tokens",
        "provider_total_tokens",
        "provider_input_cost_usd",
        "provider_cache_read_cost_usd",
        "provider_cache_write_cost_usd",
        "provider_output_cost_usd",
        "provider_total_cost_usd",
        "provider_pricing_known",
        "benchmark_replay_cost_usd",
        "selector_latency_ms",
        "provider_latency_ms",
        "total_latency_ms",
        "received_at",
        "completed_at",
        "created_at",
        "metadata_json",
    ),
    "routing_tool_skill_events": (
        "id",
        "routing_request_id",
        "event_type",
        "tool_call_id",
        "exchange_context_hash",
        "capability_id",
        "observed_name",
        "skill_version",
        "evidence_source",
        "ordinal",
    ),
    "routing_tool_result_observations": (
        "id",
        "routing_request_id",
        "tool_call_id",
        "exchange_context_hash",
        "ordinal",
    ),
}


def upgrade() -> None:
    """Create the curated human-only diagnostics surface."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}'
            ) THEN
                CREATE ROLE {READER_ROLE} NOLOGIN;
            END IF;
        END
        $migration$;
        """
    )
    op.execute("CREATE SCHEMA diagnostics")
    op.execute("REVOKE ALL ON SCHEMA diagnostics FROM PUBLIC")

    for view_name, columns in DIAGNOSTIC_VIEW_COLUMNS.items():
        op.execute(
            f"CREATE VIEW diagnostics.{view_name} "
            "WITH (security_barrier = true) AS "
            f"SELECT {', '.join(columns)} FROM public.{view_name}"
        )

    op.execute(f"GRANT USAGE ON SCHEMA diagnostics TO {READER_ROLE}")
    op.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA diagnostics TO {READER_ROLE}")
    op.execute(
        f"""
        DO $migration$
        BEGIN
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO {READER_ROLE}',
                current_database()
            );
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{DATABASE_READERS_GROUP}'
            ) THEN
                EXECUTE 'GRANT {READER_ROLE} TO "{DATABASE_READERS_GROUP}"';
            END IF;
        END
        $migration$;
        """
    )


def downgrade() -> None:
    """Remove the curated human-only diagnostics surface."""
    op.execute(
        f"""
        DO $migration$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{DATABASE_READERS_GROUP}'
            ) THEN
                EXECUTE 'REVOKE {READER_ROLE} FROM "{DATABASE_READERS_GROUP}"';
            END IF;
            EXECUTE format(
                'REVOKE CONNECT ON DATABASE %I FROM {READER_ROLE}',
                current_database()
            );
        END
        $migration$;
        """
    )
    op.execute("DROP SCHEMA diagnostics CASCADE")
    op.execute(f"DROP ROLE {READER_ROLE}")
