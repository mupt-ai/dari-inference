"""add waiting_for_tool message status

Revision ID: 5d4a8b7c9e10
Revises: a0a0294e260c
Create Date: 2026-05-04
"""

from alembic import op

revision = "5d4a8b7c9e10"
down_revision = "a0a0294e260c"
branch_labels = None
depends_on = None

OLD_STATUSES = "'queued', 'running', 'completed', 'failed'"
NEW_STATUSES = "'queued', 'running', 'waiting_for_tool', 'completed', 'failed'"


def upgrade() -> None:
    op.drop_constraint(
        "ck_sessions_last_message_status_valid", "sessions", type_="check"
    )
    op.drop_constraint("ck_messages_status_valid", "messages", type_="check")
    op.create_check_constraint(
        "ck_sessions_last_message_status_valid",
        "sessions",
        f"last_message_status IS NULL OR last_message_status IN ({NEW_STATUSES})",
    )
    op.create_check_constraint(
        "ck_messages_status_valid",
        "messages",
        f"status IN ({NEW_STATUSES})",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_sessions_last_message_status_valid", "sessions", type_="check"
    )
    op.drop_constraint("ck_messages_status_valid", "messages", type_="check")
    op.create_check_constraint(
        "ck_sessions_last_message_status_valid",
        "sessions",
        f"last_message_status IS NULL OR last_message_status IN ({OLD_STATUSES})",
    )
    op.create_check_constraint(
        "ck_messages_status_valid",
        "messages",
        f"status IN ({OLD_STATUSES})",
    )
