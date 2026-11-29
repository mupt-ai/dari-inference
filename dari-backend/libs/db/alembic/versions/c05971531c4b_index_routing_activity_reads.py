"""index routing activity reads

Activity's aggregates read a week of an organization's steps on every page
load, and each `routing_requests` row is wide: reading the heap (and the
TOASTed decision_details for the thinking level) is what made them slow.
The thinking level gets its own column, and one covering index holds every
column the aggregates touch, so they scan the index alone. A second index
finds a conversation's steps by Activity's conversation key.

Revision ID: c05971531c4b
Revises: aae32deb4499
Create Date: 2026-11-28 18:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "c05971531c4b"
down_revision = "aae32deb4499"
branch_labels = None
depends_on = None

ACTIVITY_INDEX_COLUMNS = [
    "id",
    "source_protocol",
    "router_id",
    "api_key_id",
    "attributed_user_id",
    "agent_session_id",
    "conversation_id",
    "selected_model",
    "selected_reasoning_effort",
    "selected_provider",
    "provider_key_source",
    "status",
    "request_kind",
    "model_switched",
    "prefix_warm_tokens",
    "provider_input_tokens",
    "provider_cache_read_tokens",
    "provider_cache_write_tokens",
    "provider_output_tokens",
    "provider_total_tokens",
    "provider_total_cost_usd",
    "provider_pricing_known",
    "provider_latency_ms",
    "benchmark_model_id",
    "benchmark_replay_cost_usd",
]

# An index-only scan reads the heap for every page the visibility map does
# not mark all-visible, and routing_requests only grows: vacuum every few
# thousand inserts so only the latest hours are read from the heap.
VACUUM_SETTINGS = (
    "autovacuum_vacuum_insert_threshold = 5000, "
    "autovacuum_vacuum_insert_scale_factor = 0"
)


# The ingest writes the column from now on; earlier rows take it from their
# decision_details. In batches by primary key, each committed by itself: the
# routing service titles a conversation by updating its newest rows, and one
# statement over the whole table would hold those rows locked, and the
# connections waiting on them, until it finished.
BACKFILL = """
DO $backfill$
DECLARE
    last_id text := '';
    upper_id text;
BEGIN
    LOOP
        SELECT max(id) INTO upper_id
        FROM (
            SELECT id FROM routing_requests
            WHERE id > last_id
            ORDER BY id
            LIMIT 20000
        ) batch;
        EXIT WHEN upper_id IS NULL;
        UPDATE routing_requests
        SET selected_reasoning_effort = decision_details ->> 'selected_reasoning_effort'
        WHERE id > last_id
          AND id <= upper_id
          AND selected_reasoning_effort IS NULL
          AND jsonb_typeof(decision_details -> 'selected_reasoning_effort') = 'string';
        COMMIT;
        last_id := upper_id;
    END LOOP;
END
$backfill$
"""


CONVERSATION_KEY = "coalesce(nullif(agent_session_id, ''), nullif(conversation_id, ''), id)"


def upgrade() -> None:
    """Apply the migration."""
    # Everything from the backfill on commits as it goes, so a run that stops
    # partway (a timeout, a failed concurrent build) leaves its earlier steps
    # in place with the revision unrecorded. Each step is therefore safe to
    # run again: the column and settings are skipped when present, the
    # backfill takes only the rows still empty, and an index is dropped
    # first, since a failed concurrent build leaves an invalid one behind.
    op.execute(
        "ALTER TABLE routing_requests "
        "ADD COLUMN IF NOT EXISTS selected_reasoning_effort TEXT"
    )
    op.execute(f"ALTER TABLE routing_requests SET ({VACUUM_SETTINGS})")
    with op.get_context().autocommit_block():
        op.execute(BACKFILL)
        op.drop_index(
            "ix_routing_requests_activity",
            table_name="routing_requests",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.create_index(
            "ix_routing_requests_activity",
            "routing_requests",
            ["organization_id", "received_at"],
            unique=False,
            postgresql_include=ACTIVITY_INDEX_COLUMNS,
            postgresql_concurrently=True,
        )
        op.drop_index(
            "ix_routing_requests_conversation_key",
            table_name="routing_requests",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.create_index(
            "ix_routing_requests_conversation_key",
            "routing_requests",
            ["organization_id", sa.literal_column(CONVERSATION_KEY), "received_at"],
            unique=False,
            postgresql_concurrently=True,
        )
        # The backfill rewrote most rows: until a vacuum marks their pages
        # all-visible again, an index-only scan reads the heap for each.
        op.execute("VACUUM (ANALYZE) routing_requests")


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        "ALTER TABLE routing_requests RESET "
        "(autovacuum_vacuum_insert_threshold, autovacuum_vacuum_insert_scale_factor)"
    )
    with op.get_context().autocommit_block():
        op.drop_index(
            "ix_routing_requests_conversation_key",
            table_name="routing_requests",
            postgresql_concurrently=True,
        )
        op.drop_index(
            "ix_routing_requests_activity",
            table_name="routing_requests",
            postgresql_concurrently=True,
        )
    op.drop_column("routing_requests", "selected_reasoning_effort")
