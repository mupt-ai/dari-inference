from alembic import op
import sqlalchemy as sa

"""drop legacy block depth"""

revision = "b81063fc4a8c"
down_revision = "77ac21af6f0c"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"
PREFIX_ENTRY_COLUMNS = (
    "prefix_hash",
    "loose_prefix_hash",
    "router_id",
    "conversation_id",
    "model",
    "provider",
    "next_model",
    "next_reasoning_effort",
    "message_depth",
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
)


def _create_diagnostics_view(columns: tuple[str, ...]) -> None:
    op.execute(
        "CREATE VIEW diagnostics.routing_prefix_entries "
        "WITH (security_barrier = true) AS "
        f"SELECT {', '.join(columns)} FROM public.routing_prefix_entries"
    )
    op.execute(
        "GRANT SELECT ON diagnostics.routing_prefix_entries "
        f"TO {READER_ROLE}"
    )


def upgrade() -> None:
    """Apply the migration."""
    op.execute("DROP VIEW diagnostics.routing_prefix_entries")
    op.drop_column("routing_prefix_entries", "block_depth")
    _create_diagnostics_view(PREFIX_ENTRY_COLUMNS)


def downgrade() -> None:
    """Revert the migration."""
    op.execute("DROP VIEW diagnostics.routing_prefix_entries")
    op.add_column(
        "routing_prefix_entries",
        sa.Column("block_depth", sa.INTEGER(), autoincrement=False, nullable=True),
    )
    block_depth_index = PREFIX_ENTRY_COLUMNS.index("provider_block_depth")
    legacy_columns = (
        *PREFIX_ENTRY_COLUMNS[:block_depth_index],
        "block_depth",
        *PREFIX_ENTRY_COLUMNS[block_depth_index:],
    )
    _create_diagnostics_view(legacy_columns)
