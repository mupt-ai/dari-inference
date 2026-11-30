"""let the routing service join a gateway's decision to a request row

A request a connected gateway routed and handed hosted Dari is logged by
hosted as a named model; the gateway then sends its routing decision, which
the routing service writes onto that row.
"""

from alembic import op

revision = "b7d2c4e9f1a3"
down_revision = "a5e411826caf"
branch_labels = None
depends_on = None

WRITER_ROLE = "routing_service_writer"
COLUMNS = (
    "decision_details",
    "selector_latency_ms",
    "selector_model",
    "selector_candidate_models",
    "selector_previous_model",
    "selector_reason",
    "selector_output_blob_key",
    "blob_bucket",
)


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        f"GRANT UPDATE ({', '.join(COLUMNS)}) ON public.routing_requests TO {WRITER_ROLE}"
    )


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        f"REVOKE UPDATE ({', '.join(COLUMNS)}) ON public.routing_requests FROM {WRITER_ROLE}"
    )
