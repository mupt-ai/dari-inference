"""drop user access status"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "dbc68e33203d"
down_revision = "2c708c996f88"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint("ck_users_access_status_valid", "users", type_="check")
    op.drop_index(
        op.f("ix_users_access_granted_by_user_id"),
        table_name="users",
    )
    op.drop_constraint(
        op.f("fk_users_access_granted_by_user_id_users"),
        "users",
        type_="foreignkey",
    )
    op.drop_column("users", "access_granted_at")
    op.drop_column("users", "access_status")
    op.drop_column("users", "access_granted_by_user_id")


def downgrade() -> None:
    """Revert the migration.

    Existing users are restored as approved (mirroring the grandfathering in
    2806b99d74dc) so a rollback does not lock anyone out; only rows inserted
    after the downgrade default to pending.
    """
    op.add_column(
        "users",
        sa.Column(
            "access_granted_by_user_id",
            sa.TEXT(),
            autoincrement=False,
            nullable=True,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "access_status",
            sa.TEXT(),
            server_default=sa.text("'approved'"),
            autoincrement=False,
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "access_granted_at",
            postgresql.TIMESTAMP(timezone=True),
            autoincrement=False,
            nullable=True,
        ),
    )
    op.execute("UPDATE users SET access_granted_at = created_at")
    op.alter_column(
        "users",
        "access_status",
        server_default=sa.text("'pending'"),
        existing_type=sa.TEXT(),
        existing_nullable=False,
    )
    op.create_foreign_key(
        op.f("fk_users_access_granted_by_user_id_users"),
        "users",
        "users",
        ["access_granted_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_users_access_granted_by_user_id"),
        "users",
        ["access_granted_by_user_id"],
        unique=False,
    )
    op.create_check_constraint(
        "ck_users_access_status_valid",
        "users",
        "access_status IN ('pending', 'approved')",
    )
