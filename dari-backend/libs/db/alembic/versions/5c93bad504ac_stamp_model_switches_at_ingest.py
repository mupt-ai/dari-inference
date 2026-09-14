"""stamp model switches at ingest

Revision ID: 5c93bad504ac
Revises: 049441f79155
Create Date: 2026-09-14 18:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "5c93bad504ac"
down_revision = "049441f79155"
branch_labels = None
depends_on = None

# routing_requests only grows, and its received_at histogram goes stale a week
# at a time under the default 10% analyze trigger; that stale picture is what
# steered the sessions list into a plan that replayed the week once per
# conversation. Re-analyze after ~2% of rows change instead.
ANALYZE_SETTINGS = "autovacuum_analyze_scale_factor = 0.02, autovacuum_analyze_threshold = 500"


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "routing_requests",
        sa.Column(
            "model_switched",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    # Backfill with the rule the ingest applies from now on: a step switched
    # when its model differs from the previous step's model in the same
    # context run (organization, conversation, protocol, router, key, user).
    op.execute(
        """
        WITH ordered AS (
            SELECT
                id,
                selected_model,
                lag(selected_model) OVER (
                    PARTITION BY
                        organization_id,
                        conversation_id,
                        source_protocol,
                        router_id,
                        api_key_id,
                        attributed_user_id
                    ORDER BY received_at, id
                ) AS previous_model
            FROM routing_requests
            WHERE selected_model IS NOT NULL
              AND nullif(conversation_id, '') IS NOT NULL
        )
        UPDATE routing_requests AS request
        SET model_switched = true
        FROM ordered
        WHERE ordered.id = request.id
          AND ordered.previous_model IS NOT NULL
          AND ordered.previous_model <> ordered.selected_model
        """
    )
    op.execute(f"ALTER TABLE routing_requests SET ({ANALYZE_SETTINGS})")
    op.execute("ANALYZE routing_requests")


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        "ALTER TABLE routing_requests RESET "
        "(autovacuum_analyze_scale_factor, autovacuum_analyze_threshold)"
    )
    op.drop_column("routing_requests", "model_switched")
