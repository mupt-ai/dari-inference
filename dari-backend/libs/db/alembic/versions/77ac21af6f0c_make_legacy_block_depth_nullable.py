from alembic import op
import sqlalchemy as sa

"""make legacy block depth nullable"""

revision = "77ac21af6f0c"
down_revision = "9c0c64becba5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.alter_column(
        "routing_prefix_entries",
        "block_depth",
        existing_type=sa.INTEGER(),
        nullable=True,
    )


def downgrade() -> None:
    """Revert the migration."""
    # New writers leave the retired column empty. Restore a non-null value so
    # rolling back the schema remains possible; no supported reader consumes it.
    op.execute(
        sa.text(
            """
            UPDATE routing_prefix_entries
            SET block_depth = COALESCE(pending_lease_decided_at_depth, message_depth)
            WHERE block_depth IS NULL
            """
        )
    )
    op.alter_column(
        "routing_prefix_entries",
        "block_depth",
        existing_type=sa.INTEGER(),
        nullable=False,
    )
