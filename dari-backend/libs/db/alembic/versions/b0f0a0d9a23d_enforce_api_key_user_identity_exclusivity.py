"""enforce api key user identity exclusivity"""

from alembic import op
import sqlalchemy as sa

revision = "b0f0a0d9a23d"
down_revision = "60af69cd113f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        sa.text(
            """
            UPDATE organization_api_keys
            SET attributed_to_user_id = NULL
            WHERE created_for_user_id IS NOT NULL
              AND attributed_to_user_id IS NOT NULL
            """
        )
    )
    op.create_check_constraint(
        "ck_organization_api_keys_user_identity_exclusive",
        "organization_api_keys",
        "created_for_user_id IS NULL OR attributed_to_user_id IS NULL",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_organization_api_keys_user_identity_exclusive",
        "organization_api_keys",
        type_="check",
    )
