"""backfill null request blob formats"""

from alembic import op

revision = "44aa9d7c4dc2"
down_revision = "07b0a709b6f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration.

    While 07b0a709b6f6 rolled out, still-live pre-format API revisions kept
    inserting retained-request rows without request_blob_format (the column's
    rollout server_default had been removed), leaving blob-bearing rows with a
    NULL format that reads reject. Those writers only ever produced the legacy
    chat projection format, so stamp it explicitly.
    """
    op.execute(
        "UPDATE routing_requests "
        "SET request_blob_format = 'chat_projection_v1' "
        "WHERE request_blob_key IS NOT NULL AND request_blob_format IS NULL"
    )


def downgrade() -> None:
    """Revert the migration.

    No-op: the repaired rows are indistinguishable from rows that were written
    with an explicit format, and restoring NULLs would recreate broken state.
    """
