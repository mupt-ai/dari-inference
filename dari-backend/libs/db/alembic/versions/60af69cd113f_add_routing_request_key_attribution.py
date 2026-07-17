"""add routing request key attribution"""

from alembic import op
import sqlalchemy as sa

revision = "60af69cd113f"
down_revision = "9bc2e80bb5d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    # Clear legacy assignments before enforcing same-organization membership.
    op.execute(
        sa.text(
            """
            UPDATE organization_api_keys AS api_key
            SET attributed_to_user_id = NULL
            WHERE api_key.attributed_to_user_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM organization_memberships AS membership
                  WHERE membership.organization_id = api_key.organization_id
                    AND membership.user_id = api_key.attributed_to_user_id
              )
            """
        )
    )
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
    op.drop_constraint(
        "fk_organization_api_keys_attributed_to_user_id_users",
        "organization_api_keys",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_organization_api_keys_attribution_membership",
        "organization_api_keys",
        "organization_memberships",
        ["organization_id", "attributed_to_user_id"],
        ["organization_id", "user_id"],
        ondelete="RESTRICT",
    )
    op.add_column("routing_requests", sa.Column("api_key_id", sa.Text(), nullable=True))
    op.add_column(
        "routing_requests", sa.Column("attributed_user_id", sa.Text(), nullable=True)
    )
    op.create_index(
        "ix_routing_requests_api_key_id_created_at",
        "routing_requests",
        ["api_key_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_routing_requests_org_attributed_user_created_at",
        "routing_requests",
        ["organization_id", "attributed_user_id", "created_at"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_routing_requests_attributed_user_id_users",
        "routing_requests",
        "users",
        ["attributed_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_routing_requests_api_key_id_organization_api_keys",
        "routing_requests",
        "organization_api_keys",
        ["api_key_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_constraint(
        "ck_organization_api_keys_user_identity_exclusive",
        "organization_api_keys",
        type_="check",
    )
    op.drop_constraint(
        "fk_routing_requests_api_key_id_organization_api_keys",
        "routing_requests",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_routing_requests_attributed_user_id_users",
        "routing_requests",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_routing_requests_org_attributed_user_created_at",
        table_name="routing_requests",
    )
    op.drop_index(
        "ix_routing_requests_api_key_id_created_at",
        table_name="routing_requests",
    )
    op.drop_column("routing_requests", "attributed_user_id")
    op.drop_column("routing_requests", "api_key_id")
    op.drop_constraint(
        "fk_organization_api_keys_attribution_membership",
        "organization_api_keys",
        type_="foreignkey",
    )
    op.create_foreign_key(
        "fk_organization_api_keys_attributed_to_user_id_users",
        "organization_api_keys",
        "users",
        ["attributed_to_user_id"],
        ["id"],
        ondelete="RESTRICT",
    )
