"""add user access status"""

from alembic import op
import sqlalchemy as sa

revision = "2806b99d74dc"
down_revision = "0c3e1f5a9b7d"
branch_labels = None
depends_on = None

USER_ACCESS_STATUS_ENUM = sa.Enum(
    "pending",
    "approved",
    name="user_access_status",
    native_enum=False,
)


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "users",
        sa.Column(
            "access_status",
            USER_ACCESS_STATUS_ENUM,
            server_default=sa.text("'approved'"),
            nullable=False,
        ),
    )
    op.add_column(
        "users",
        sa.Column("access_granted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("access_granted_by_user_id", sa.Text(), nullable=True),
    )
    op.execute("UPDATE users SET access_granted_at = created_at")
    op.alter_column(
        "users",
        "access_status",
        server_default=sa.text("'pending'"),
        existing_type=USER_ACCESS_STATUS_ENUM,
        existing_nullable=False,
    )
    op.create_check_constraint(
        "ck_users_access_status_valid",
        "users",
        "access_status IN ('pending', 'approved')",
    )
    op.create_index(
        op.f("ix_users_access_granted_by_user_id"),
        "users",
        ["access_granted_by_user_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_users_access_granted_by_user_id_users",
        "users",
        "users",
        ["access_granted_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "fk_users_access_granted_by_user_id_users",
        "users",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_users_access_granted_by_user_id"), table_name="users")
    op.drop_constraint("ck_users_access_status_valid", "users", type_="check")
    op.drop_column("users", "access_granted_by_user_id")
    op.drop_column("users", "access_granted_at")
    op.drop_column("users", "access_status")
