"""drop admission stamp columns and leases

Revision ID: 5006fa81d284
Revises: 1420307513c3
Create Date: 2026-09-15 00:20:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "5006fa81d284"
down_revision = "1420307513c3"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"

# The diagnostics view over routing_requests depends on the dropped columns, so
# it is recreated around the drop. It also picks up model_switched, which the
# table gained after the view was last rebuilt.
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
    "billing_reconciliation_attempted_at",
    "model_switched",
)
STAMPED_ROUTING_REQUEST_COLUMNS = (
    *ROUTING_REQUEST_COLUMNS[:-4],
    "billing_policy_version",
    "admitted_at",
    *ROUTING_REQUEST_COLUMNS[-4:-1],
)
LEASE_COLUMNS = (
    "request_id",
    "organization_id",
    "expires_at",
    "counts_toward_concurrency",
)


def _create_view(view_name: str, columns: tuple[str, ...]) -> None:
    op.execute(
        f"CREATE VIEW diagnostics.{view_name} WITH (security_barrier = true) AS "
        f"SELECT {', '.join(columns)} FROM public.{view_name}"
    )
    op.execute(f"GRANT SELECT ON diagnostics.{view_name} TO {READER_ROLE}")


def upgrade() -> None:
    """Apply the migration."""
    op.execute("DROP VIEW diagnostics.routing_request_leases")
    op.execute("DROP VIEW diagnostics.routing_requests")
    op.drop_index(
        op.f("ix_routing_request_leases_counting_organization_expires_at"),
        table_name="routing_request_leases",
        postgresql_where="(counts_toward_concurrency = true)",
    )
    op.drop_index(
        op.f("ix_routing_request_leases_expires_at"),
        table_name="routing_request_leases",
    )
    op.drop_table("routing_request_leases")
    op.drop_column("routing_requests", "admitted_at")
    op.drop_column("routing_requests", "billing_policy_version")
    _create_view("routing_requests", ROUTING_REQUEST_COLUMNS)


def downgrade() -> None:
    """Revert the migration."""
    op.execute("DROP VIEW diagnostics.routing_requests")
    op.add_column(
        "routing_requests",
        sa.Column(
            "billing_policy_version", sa.TEXT(), autoincrement=False, nullable=True
        ),
    )
    op.add_column(
        "routing_requests",
        sa.Column(
            "admitted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
    )
    op.create_table(
        "routing_request_leases",
        sa.Column("request_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column("organization_id", sa.TEXT(), autoincrement=False, nullable=False),
        sa.Column(
            "expires_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column(
            "counts_toward_concurrency",
            sa.BOOLEAN(),
            server_default=sa.text("true"),
            autoincrement=False,
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_routing_request_leases_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("request_id", name=op.f("routing_request_leases_pkey")),
    )
    op.create_index(
        op.f("ix_routing_request_leases_expires_at"),
        "routing_request_leases",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_routing_request_leases_counting_organization_expires_at"),
        "routing_request_leases",
        ["organization_id", "expires_at"],
        unique=False,
        postgresql_where="(counts_toward_concurrency = true)",
    )
    _create_view("routing_requests", STAMPED_ROUTING_REQUEST_COLUMNS)
    _create_view("routing_request_leases", LEASE_COLUMNS)
