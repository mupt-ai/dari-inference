"""Add session queue infrastructure."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1245d28552a"
down_revision: str | None = "0002_add_source_snapshots"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "session_executions",
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("lease_token", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('idle', 'active')",
            name="ck_session_executions_state_valid",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name="fk_session_executions_session_id_sessions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.execute(
        """
        INSERT INTO session_executions (session_id, state, created_at, updated_at)
        SELECT sessions.id, 'idle', sessions.created_at, sessions.created_at
        FROM sessions
        WHERE NOT EXISTS (
            SELECT 1
            FROM session_executions
            WHERE session_executions.session_id = sessions.id
        )
        """
    )

    op.add_column("messages", sa.Column("sequence_number", sa.Integer(), nullable=True))
    op.execute(
        """
        WITH ranked AS (
            SELECT
                id,
                ROW_NUMBER() OVER (
                    PARTITION BY session_id
                    ORDER BY created_at, id
                ) AS sequence_number
            FROM messages
        )
        UPDATE messages
        SET sequence_number = ranked.sequence_number
        FROM ranked
        WHERE messages.id = ranked.id
        """
    )
    op.alter_column("messages", "sequence_number", nullable=False)
    op.create_check_constraint(
        "ck_messages_sequence_number_positive",
        "messages",
        "sequence_number >= 1",
    )
    op.create_unique_constraint(
        "uq_messages_session_id_sequence_number",
        "messages",
        ["session_id", "sequence_number"],
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "uq_messages_session_id_sequence_number",
        "messages",
        type_="unique",
    )
    op.drop_constraint(
        "ck_messages_sequence_number_positive",
        "messages",
        type_="check",
    )
    op.drop_column("messages", "sequence_number")
    op.drop_table("session_executions")
