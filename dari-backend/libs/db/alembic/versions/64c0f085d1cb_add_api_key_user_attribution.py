"""add api key user attribution"""

from alembic import op
import sqlalchemy as sa

revision = "64c0f085d1cb"
down_revision = "a71e4c29d503"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column(
        "organization_api_keys",
        sa.Column("attributed_to_user_id", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_organization_api_keys_attributed_to_user_id"),
        "organization_api_keys",
        ["attributed_to_user_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_organization_api_keys_attributed_to_user_id_users",
        "organization_api_keys",
        "users",
        ["attributed_to_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "fk_organization_api_keys_attributed_to_user_id_users",
        "organization_api_keys",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_organization_api_keys_attributed_to_user_id"),
        table_name="organization_api_keys",
    )
    op.drop_column("organization_api_keys", "attributed_to_user_id")
