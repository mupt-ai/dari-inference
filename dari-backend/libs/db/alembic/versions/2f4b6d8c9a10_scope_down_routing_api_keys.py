"""add model routers and api key scopes"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "2f4b6d8c9a10"
down_revision = "15d9aa62e48f"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS routing_provider_calls CASCADE")
    op.execute("DROP TABLE IF EXISTS routing_generations CASCADE")
    op.execute("DROP TABLE IF EXISTS routing_api_keys CASCADE")
    op.add_column(
        "organization_api_keys",
        sa.Column("scopes", JSON_TYPE, nullable=True),
    )
    op.execute("UPDATE organization_api_keys SET scopes = '[\"platform\"]'")
    op.alter_column("organization_api_keys", "scopes", nullable=False)
    op.create_table(
        "model_routers",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled_models", JSON_TYPE, nullable=False),
        sa.Column("provider_names", JSON_TYPE, nullable=False),
        sa.Column("provider_keys_ciphertext", sa.Text(), nullable=False),
        sa.Column("provider_keys_kms_key_name", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.Text(), nullable=False),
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
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_model_routers_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_model_routers_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_routers_organization_id_created_at",
        "model_routers",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_routers_created_by_user_id"),
        "model_routers",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_routers_organization_id"),
        "model_routers",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_model_routers_organization_id"), table_name="model_routers")
    op.drop_index(
        op.f("ix_model_routers_created_by_user_id"), table_name="model_routers"
    )
    op.drop_index(
        "ix_model_routers_organization_id_created_at", table_name="model_routers"
    )
    op.drop_table("model_routers")
    op.drop_column("organization_api_keys", "scopes")

    op.create_table(
        "routing_api_keys",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("key_prefix", sa.Text(), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_routing_api_keys_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_hash", name="uq_routing_api_keys_key_hash"),
    )
    op.create_index(
        op.f("ix_routing_api_keys_user_id"),
        "routing_api_keys",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_routing_api_keys_user_id_created_at",
        "routing_api_keys",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "routing_generations",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("api_key_id", sa.Text(), nullable=False),
        sa.Column("requested_model", sa.Text(), nullable=False),
        sa.Column("selected_model", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("stream", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("prompt_tokens", sa.BigInteger(), nullable=True),
        sa.Column("completion_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_json", JSON_TYPE, nullable=True),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["routing_api_keys.id"],
            name="fk_routing_generations_api_key_id_routing_api_keys",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_routing_generations_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_routing_generations_request_id",
        "routing_generations",
        ["request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_routing_generations_api_key_id"),
        "routing_generations",
        ["api_key_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_routing_generations_user_id"),
        "routing_generations",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_routing_generations_user_id_created_at",
        "routing_generations",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "routing_provider_calls",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("generation_id", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("api", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("upstream_generation_id", sa.Text(), nullable=True),
        sa.Column("upstream_request_id", sa.Text(), nullable=True),
        sa.Column("upstream_response_id", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("prompt_tokens", sa.BigInteger(), nullable=True),
        sa.Column("completion_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_tokens", sa.BigInteger(), nullable=True),
        sa.Column("latency_ms", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_json", JSON_TYPE, nullable=True),
        sa.ForeignKeyConstraint(
            ["generation_id"],
            ["routing_generations.id"],
            name="fk_routing_provider_calls_generation_id_routing_generations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_routing_provider_calls_generation_id"),
        "routing_provider_calls",
        ["generation_id"],
        unique=False,
    )
    op.create_index(
        "ix_routing_provider_calls_generation_id_created_at",
        "routing_provider_calls",
        ["generation_id", "created_at"],
        unique=False,
    )
