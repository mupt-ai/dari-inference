"""expose billing diagnostics

Revision ID: 6b1e2f0c9a47
Revises: d03b98c5674d
Create Date: 2026-09-08 21:40:00.000000
"""

from alembic import op

revision = "6b1e2f0c9a47"
down_revision = "d03b98c5674d"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"

# The routing_requests diagnostics view was frozen when it was created and never
# followed the table. These are the columns it exposed until this migration.
LEGACY_ROUTING_REQUEST_COLUMNS = (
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
)

# Everything the table gained since: harness session identity, the benchmark
# replay facts, and the savings-billing stamp and terminal facts.
ROUTING_REQUEST_COLUMNS = (
    *LEGACY_ROUTING_REQUEST_COLUMNS,
    "agent_session_id",
    "benchmark_model_id",
    "benchmark_estimator_version",
    "benchmark_replay_raw_cost_usd",
    "benchmark_input_rate_usd_per_mtok",
    "benchmark_cached_input_rate_usd_per_mtok",
    "benchmark_cache_write_rate_usd_per_mtok",
    "benchmark_output_rate_usd_per_mtok",
    "billing_policy_version",
    "admitted_at",
    "billing_terminal_outcome",
    "billing_provider_attempts",
    "billing_reconciliation_attempted_at",
)

BILLING_VIEW_COLUMNS = {
    "routing_billing_events": (
        "id",
        "organization_id",
        "routing_request_id",
        "request_id",
        "billing_policy_version",
        "event_schema_version",
        "provider_attempts",
        "provider",
        "model",
        "provider_key_source",
        "provider_request_id",
        "provider_input_tokens",
        "provider_cache_read_tokens",
        "provider_cache_write_tokens",
        "provider_output_tokens",
        "provider_input_cost_usd",
        "provider_cache_read_cost_usd",
        "provider_cache_write_cost_usd",
        "provider_output_cost_usd",
        "provider_cost_usd",
        "provider_pricing_known",
        "billable_provider_cost_usd",
        "benchmark_replay_cost_usd",
        "benchmark_pricing_known",
        "raw_savings_usd",
        "positive_savings_usd",
        "router_fee_usd",
        "customer_charge_usd",
        "terminal_outcome",
        "admitted_at",
        "finalized_at",
        "created_at",
        "updated_at",
    ),
    "organization_billing_state": (
        "organization_id",
        "stripe_customer_id",
        "billing_policy_version",
        "activated_at",
        "balance_usd",
        "next_known_expiry_at",
        "auto_reload_requested",
        "auto_reload_operational_status",
        "auto_reload_attention_reason",
        "auto_reload_action_payment_intent_id",
        "last_successful_payment_at",
        "concurrency_limit_override",
        "risk_block_reason",
        "risk_blocked_at",
        "payment_method_desired_id",
        "payment_method_confirmed_id",
        "payment_method_setup_session_id",
        "updated_at",
    ),
    "routing_request_leases": (
        "request_id",
        "organization_id",
        "expires_at",
        "counts_toward_concurrency",
    ),
}


def _create_view(view_name: str, columns: tuple[str, ...]) -> None:
    op.execute(
        f"CREATE VIEW diagnostics.{view_name} WITH (security_barrier = true) AS "
        f"SELECT {', '.join(columns)} FROM public.{view_name}"
    )
    op.execute(f"GRANT SELECT ON diagnostics.{view_name} TO {READER_ROLE}")


def upgrade() -> None:
    """Apply the migration."""
    op.execute("DROP VIEW diagnostics.routing_requests")
    _create_view("routing_requests", ROUTING_REQUEST_COLUMNS)
    for view_name, columns in BILLING_VIEW_COLUMNS.items():
        _create_view(view_name, columns)


def downgrade() -> None:
    """Revert the migration."""
    for view_name in reversed(BILLING_VIEW_COLUMNS):
        op.execute(f"DROP VIEW diagnostics.{view_name}")
    op.execute("DROP VIEW diagnostics.routing_requests")
    _create_view("routing_requests", LEGACY_ROUTING_REQUEST_COLUMNS)
