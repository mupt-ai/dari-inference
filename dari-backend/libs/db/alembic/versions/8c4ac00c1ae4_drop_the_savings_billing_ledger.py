"""drop the savings billing ledger

Revision ID: 8c4ac00c1ae4
Revises: 5006fa81d284
Create Date: 2026-09-15 00:40:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "8c4ac00c1ae4"
down_revision = "5006fa81d284"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"

# The four ledger tables never held a row in dev or prod. The routing_requests
# diagnostics view depends on the reconciliation column, so it is recreated
# around the drop; the two ledger views go with their tables.
ROUTING_REQUEST_COLUMNS = (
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
    "agent_session_id",
    "benchmark_model_id",
    "benchmark_estimator_version",
    "benchmark_replay_raw_cost_usd",
    "benchmark_input_rate_usd_per_mtok",
    "benchmark_cached_input_rate_usd_per_mtok",
    "benchmark_cache_write_rate_usd_per_mtok",
    "benchmark_output_rate_usd_per_mtok",
    "billing_terminal_outcome",
    "billing_provider_attempts",
    "model_switched",
)
RECONCILED_ROUTING_REQUEST_COLUMNS = (
    *ROUTING_REQUEST_COLUMNS[:-1],
    "billing_reconciliation_attempted_at",
    "model_switched",
)
LEDGER_VIEW_COLUMNS = {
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
}


def _create_view(view_name: str, columns: tuple[str, ...]) -> None:
    op.execute(
        f"CREATE VIEW diagnostics.{view_name} WITH (security_barrier = true) AS "
        f"SELECT {', '.join(columns)} FROM public.{view_name}"
    )
    op.execute(f"GRANT SELECT ON diagnostics.{view_name} TO {READER_ROLE}")


def upgrade() -> None:
    """Apply the migration."""
    for view_name in LEDGER_VIEW_COLUMNS:
        op.execute(f"DROP VIEW diagnostics.{view_name}")
    op.execute("DROP VIEW diagnostics.routing_requests")
    op.drop_index(
        op.f("ix_routing_billing_events_organization_finalized_at"),
        table_name="routing_billing_events",
    )
    op.drop_index(
        op.f("ix_routing_billing_events_routing_request_id"),
        table_name="routing_billing_events",
    )
    op.drop_index(
        op.f("uq_routing_billing_events_request_id"),
        table_name="routing_billing_events",
    )
    op.drop_table("routing_billing_events")
    op.drop_table("organization_billing_state")
    op.drop_index(
        op.f("ix_billing_funding_receipts_organization_created_at"),
        table_name="billing_funding_receipts",
    )
    op.drop_index(
        op.f("uq_billing_funding_receipts_metronome_instrument_id"),
        table_name="billing_funding_receipts",
        postgresql_where="(metronome_instrument_id IS NOT NULL)",
    )
    op.drop_index(
        op.f("uq_billing_funding_receipts_trial_claim_key"),
        table_name="billing_funding_receipts",
        postgresql_where="(trial_claim_key IS NOT NULL)",
    )
    op.drop_table("billing_funding_receipts")
    op.drop_index(
        op.f("ix_billing_purchase_operations_organization_created_at"),
        table_name="billing_purchase_operations",
    )
    op.drop_index(
        op.f("uq_billing_purchase_operations_active_org"),
        table_name="billing_purchase_operations",
        postgresql_where="(status = ANY (ARRAY['pending'::text, 'action_required'::text]))",
    )
    op.drop_index(
        op.f("uq_billing_purchase_operations_org_purchase_id"),
        table_name="billing_purchase_operations",
    )
    op.drop_table("billing_purchase_operations")
    op.drop_constraint(
        "ck_routing_requests_billing_reconciliation_attempt_coherent",
        "routing_requests",
        type_="check",
    )
    op.drop_column("routing_requests", "billing_reconciliation_attempted_at")
    _create_view("routing_requests", ROUTING_REQUEST_COLUMNS)


def downgrade() -> None:
    """Revert the migration."""
    op.execute("DROP VIEW diagnostics.routing_requests")
    op.add_column(
        "routing_requests",
        sa.Column(
            "billing_reconciliation_attempted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_routing_requests_billing_reconciliation_attempt_coherent",
        "routing_requests",
        "billing_reconciliation_attempted_at IS NULL OR "
        "(completed_at IS NOT NULL AND billing_reconciliation_attempted_at >= completed_at)",
    )
    op.create_table(
        "billing_purchase_operations",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("purchase_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "amount_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "requested_expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "metronome_idempotency_key", sa.TEXT(), autoincrement=False, nullable=False
        ),
        sa.Column("status", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("metronome_commit_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "metronome_invoice_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "stripe_payment_intent_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column("failure_code", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("last_error", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "completed_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "((status = ANY (ARRAY['succeeded'::text, 'failed'::text])) AND completed_at IS NOT NULL OR (status = ANY (ARRAY['pending'::text, 'action_required'::text])) AND completed_at IS NULL)",
            name=op.f("ck_billing_purchase_operations_completion_time_coherent"),
        ),
        sa.CheckConstraint(
            "(status <> 'action_required'::text OR metronome_commit_id IS NOT NULL AND metronome_invoice_id IS NOT NULL AND stripe_payment_intent_id IS NOT NULL)",
            name=op.f("ck_billing_purchase_operations_action_reference_present"),
        ),
        sa.CheckConstraint(
            "(status <> 'succeeded'::text OR metronome_commit_id IS NOT NULL AND metronome_invoice_id IS NOT NULL AND stripe_payment_intent_id IS NOT NULL)",
            name=op.f("ck_billing_purchase_operations_success_evidence_present"),
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['pending'::text, 'action_required'::text, 'succeeded'::text, 'failed'::text])",
            name=op.f("ck_billing_purchase_operations_status_valid"),
        ),
        sa.CheckConstraint(
            "(amount_usd >= 5.00 AND amount_usd <= 500.00)",
            name=op.f("ck_billing_purchase_operations_amount_in_range"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_billing_purchase_operations_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("billing_purchase_operations_pkey")),
        sa.UniqueConstraint(
            "metronome_commit_id",
            name=op.f("uq_billing_purchase_operations_metronome_commit_id"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
        sa.UniqueConstraint(
            "metronome_idempotency_key",
            name=op.f("uq_billing_purchase_operations_metronome_idempotency_key"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
        sa.UniqueConstraint(
            "metronome_invoice_id",
            name=op.f("uq_billing_purchase_operations_metronome_invoice_id"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
        sa.UniqueConstraint(
            "stripe_payment_intent_id",
            name=op.f("uq_billing_purchase_operations_stripe_payment_intent_id"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("uq_billing_purchase_operations_org_purchase_id"),
        "billing_purchase_operations",
        ["organization_id", "purchase_id"],
        unique=True,
    )
    op.create_index(
        op.f("uq_billing_purchase_operations_active_org"),
        "billing_purchase_operations",
        ["organization_id"],
        unique=True,
        postgresql_where="(status = ANY (ARRAY['pending'::text, 'action_required'::text]))",
    )
    op.create_index(
        op.f("ix_billing_purchase_operations_organization_created_at"),
        "billing_purchase_operations",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "billing_funding_receipts",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("funding_kind", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("source_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("trial_claim_key", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "requested_amount_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "requested_expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("status", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "metronome_instrument_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column("actor_user_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("note", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "funding_kind = ANY (ARRAY['trial'::text, 'admin_grant'::text, 'manual_purchase'::text, 'auto_reload'::text])",
            name=op.f("ck_billing_funding_receipts_kind_valid"),
        ),
        sa.CheckConstraint(
            "source_id <> ''::text",
            name=op.f("ck_billing_funding_receipts_source_id_non_empty"),
        ),
        sa.CheckConstraint(
            "(status <> 'released'::text OR metronome_instrument_id IS NOT NULL)",
            name=op.f("ck_billing_funding_receipts_release_instrument_present"),
        ),
        sa.CheckConstraint(
            "status = ANY (ARRAY['pending'::text, 'released'::text, 'failed'::text])",
            name=op.f("ck_billing_funding_receipts_status_valid"),
        ),
        sa.CheckConstraint(
            "requested_amount_usd > 0::numeric",
            name=op.f("ck_billing_funding_receipts_amount_positive"),
        ),
        sa.CheckConstraint(
            "requested_expires_at IS NOT NULL",
            name=op.f("ck_billing_funding_receipts_requested_expiry_present"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_billing_funding_receipts_actor_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_billing_funding_receipts_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("billing_funding_receipts_pkey")),
        sa.UniqueConstraint(
            "organization_id",
            "funding_kind",
            "source_id",
            name=op.f("uq_billing_funding_receipts_source"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_index(
        op.f("uq_billing_funding_receipts_trial_claim_key"),
        "billing_funding_receipts",
        ["trial_claim_key"],
        unique=True,
        postgresql_where="(trial_claim_key IS NOT NULL)",
    )
    op.create_index(
        op.f("uq_billing_funding_receipts_metronome_instrument_id"),
        "billing_funding_receipts",
        ["metronome_instrument_id"],
        unique=True,
        postgresql_where="(metronome_instrument_id IS NOT NULL)",
    )
    op.create_index(
        op.f("ix_billing_funding_receipts_organization_created_at"),
        "billing_funding_receipts",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "organization_billing_state",
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("stripe_customer_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "billing_policy_version",
            sa.TEXT(),
            server_default=sa.text("'legacy'::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "activated_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "balance_usd",
            sa.NUMERIC(precision=20, scale=10),
            server_default=sa.text("0"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "next_known_expiry_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "auto_reload_requested",
            sa.BOOLEAN(),
            server_default=sa.text("false"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "auto_reload_operational_status",
            sa.TEXT(),
            server_default=sa.text("'disabled'::text"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "auto_reload_attention_reason",
            sa.TEXT(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "auto_reload_action_payment_intent_id",
            sa.TEXT(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "last_successful_payment_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "concurrency_limit_override",
            sa.INTEGER(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column("risk_block_reason", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "risk_blocked_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "payment_method_desired_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "payment_method_confirmed_id", sa.TEXT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "payment_method_setup_session_id",
            sa.TEXT(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "(auto_reload_operational_status = 'action_required'::text AND auto_reload_action_payment_intent_id IS NOT NULL OR auto_reload_operational_status <> 'action_required'::text AND auto_reload_action_payment_intent_id IS NULL)",
            name=op.f("ck_organization_billing_state_reload_action_coherent"),
        ),
        sa.CheckConstraint(
            "auto_reload_operational_status = ANY (ARRAY['disabled'::text, 'pending'::text, 'enabled'::text, 'action_required'::text, 'failed'::text])",
            name=op.f("ck_organization_billing_state_reload_status_valid"),
        ),
        sa.CheckConstraint(
            "billing_policy_version = ANY (ARRAY['legacy'::text, 'savings_v1'::text])",
            name=op.f("ck_org_billing_state_policy_version_valid"),
        ),
        sa.CheckConstraint(
            "(stripe_customer_id IS NOT NULL OR last_successful_payment_at IS NULL AND auto_reload_requested = false AND auto_reload_operational_status = 'disabled'::text)",
            name=op.f("ck_organization_billing_state_payment_stripe_id_present"),
        ),
        sa.CheckConstraint(
            "(concurrency_limit_override IS NULL OR concurrency_limit_override > 0)",
            name=op.f("ck_organization_billing_state_concurrency_override_positive"),
        ),
        sa.CheckConstraint(
            "(risk_block_reason IS NULL AND risk_blocked_at IS NULL OR risk_block_reason IS NOT NULL AND risk_blocked_at IS NOT NULL)",
            name=op.f("ck_organization_billing_state_risk_block_coherent"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_organization_billing_state_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "organization_id", name=op.f("organization_billing_state_pkey")
        ),
        sa.UniqueConstraint(
            "stripe_customer_id",
            name=op.f("uq_organization_billing_state_stripe_customer_id"),
            postgresql_include=[],
            postgresql_nulls_not_distinct=False,
        ),
    )
    op.create_table(
        "routing_billing_events",
        sa.Column("id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("routing_request_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("request_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "billing_policy_version", sa.TEXT(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "event_schema_version", sa.INTEGER(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "provider_attempts",
            postgresql.JSONB(astext_type=sa.Text()),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("provider", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("model", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("provider_key_source", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column("provider_request_id", sa.TEXT(), autoincrement=False, nullable=True),
        sa.Column(
            "provider_input_tokens", sa.BIGINT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "provider_cache_read_tokens",
            sa.BIGINT(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "provider_cache_write_tokens",
            sa.BIGINT(),
            autoincrement=False,
            nullable=True,
        ),
        sa.Column(
            "provider_output_tokens", sa.BIGINT(), autoincrement=False, nullable=True
        ),
        sa.Column(
            "provider_input_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "provider_cache_read_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "provider_cache_write_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "provider_output_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "provider_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "provider_pricing_known", sa.BOOLEAN(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "billable_provider_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "benchmark_replay_cost_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "benchmark_pricing_known", sa.BOOLEAN(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "raw_savings_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "positive_savings_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "router_fee_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "customer_charge_usd",
            sa.NUMERIC(precision=20, scale=10),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("terminal_outcome", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "admitted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "finalized_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            autoincrement=False,
            nullable=False,
        ),
        sa.CheckConstraint(
            "billing_policy_version = ANY (ARRAY['legacy'::text, 'savings_v1'::text])",
            name=op.f("ck_routing_billing_events_policy_version_valid"),
        ),
        sa.CheckConstraint(
            "(id <> ''::text AND length(id) <= 128)",
            name=op.f("ck_routing_billing_events_id_valid"),
        ),
        sa.CheckConstraint(
            "(provider_key_source IS NULL OR (provider_key_source = ANY (ARRAY['managed'::text, 'user'::text, 'subscription'::text])))",
            name=op.f("ck_routing_billing_events_key_source_valid"),
        ),
        sa.CheckConstraint(
            "request_id <> ''::text",
            name=op.f("ck_routing_billing_events_request_id_non_empty"),
        ),
        sa.CheckConstraint(
            "terminal_outcome = ANY (ARRAY['completed'::text, 'customer_canceled'::text, 'provider_failed'::text, 'selection'::text])",
            name=op.f("ck_routing_billing_events_terminal_outcome_valid"),
        ),
        sa.CheckConstraint(
            "billable_provider_cost_usd <= provider_cost_usd",
            name=op.f("ck_routing_billing_events_billable_provider_cost_bounded"),
        ),
        sa.CheckConstraint(
            "customer_charge_usd = (billable_provider_cost_usd + router_fee_usd)",
            name=op.f("ck_routing_billing_events_customer_charge_components"),
        ),
        sa.CheckConstraint(
            "event_schema_version > 0",
            name=op.f("ck_routing_billing_events_schema_version_positive"),
        ),
        sa.CheckConstraint(
            "finalized_at >= admitted_at",
            name=op.f("ck_routing_billing_events_time_ordered"),
        ),
        sa.CheckConstraint(
            "positive_savings_usd =\nCASE\n    WHEN raw_savings_usd > 0::numeric THEN raw_savings_usd\n    ELSE 0::numeric\nEND",
            name=op.f("ck_routing_billing_events_positive_savings_clamped"),
        ),
        sa.CheckConstraint(
            "provider_cost_usd = (provider_input_cost_usd + provider_cache_read_cost_usd + provider_cache_write_cost_usd + provider_output_cost_usd)",
            name=op.f("ck_routing_billing_events_provider_cost_components"),
        ),
        sa.CheckConstraint(
            "(provider_input_cost_usd >= 0::numeric AND provider_cache_read_cost_usd >= 0::numeric AND provider_cache_write_cost_usd >= 0::numeric AND provider_output_cost_usd >= 0::numeric AND provider_cost_usd >= 0::numeric AND billable_provider_cost_usd >= 0::numeric AND benchmark_replay_cost_usd >= 0::numeric AND positive_savings_usd >= 0::numeric AND router_fee_usd >= 0::numeric AND customer_charge_usd >= 0::numeric)",
            name=op.f("ck_routing_billing_events_money_nonnegative"),
        ),
        sa.CheckConstraint(
            "(provider_input_tokens IS NULL OR provider_input_tokens >= 0) AND (provider_cache_read_tokens IS NULL OR provider_cache_read_tokens >= 0) AND (provider_cache_write_tokens IS NULL OR provider_cache_write_tokens >= 0) AND (provider_output_tokens IS NULL OR provider_output_tokens >= 0)",
            name=op.f("ck_routing_billing_events_tokens_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_routing_billing_events_organization_id_organizations"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["routing_request_id"],
            ["routing_requests.id"],
            name=op.f("fk_routing_billing_events_routing_request_id_routing_requests"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("routing_billing_events_pkey")),
    )
    op.create_index(
        op.f("uq_routing_billing_events_request_id"),
        "routing_billing_events",
        ["request_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_routing_billing_events_routing_request_id"),
        "routing_billing_events",
        ["routing_request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_routing_billing_events_organization_finalized_at"),
        "routing_billing_events",
        ["organization_id", "finalized_at"],
        unique=False,
    )
    _create_view("routing_requests", RECONCILED_ROUTING_REQUEST_COLUMNS)
    for view_name, columns in LEDGER_VIEW_COLUMNS.items():
        _create_view(view_name, columns)
