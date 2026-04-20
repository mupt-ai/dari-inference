"""add sessions created_by_user_id"""

from alembic import op
import sqlalchemy as sa

revision = "d029362eb71a"
down_revision = "a7f2d3c91b4e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "sessions",
        sa.Column("created_by_user_id", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_sessions_created_by_user_id"),
        "sessions",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_sessions_created_by_user_id_users",
        "sessions",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "fk_sessions_created_by_user_id_users",
        "sessions",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_sessions_created_by_user_id"), table_name="sessions")
    op.drop_column("sessions", "created_by_user_id")
