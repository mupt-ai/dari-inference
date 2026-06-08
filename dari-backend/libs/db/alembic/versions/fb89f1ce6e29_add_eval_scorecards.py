"""add eval scorecards"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "fb89f1ce6e29"
down_revision = "2f4b6d8c9a10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "evals",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("metric_name", sa.Text(), nullable=False),
        sa.Column("metric_unit", sa.Text(), nullable=True),
        sa.Column("higher_is_better", sa.Boolean(), nullable=False),
        sa.Column("visibility", sa.Text(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "source_kind in ('dari_curated', 'user_upload')",
            name="ck_evals_source_kind_values",
        ),
        sa.CheckConstraint(
            "visibility in ('global', 'organization')",
            name="ck_evals_visibility_values",
        ),
        sa.CheckConstraint(
            "(visibility = 'global' and organization_id is null) or "
            "(visibility = 'organization' and organization_id is not null)",
            name="ck_evals_visibility_organization_consistency",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_evals_created_by_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_evals_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_evals_created_by_user_id"),
        "evals",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_evals_organization_id"),
        "evals",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_evals_organization_id_created_at",
        "evals",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_evals_visibility_created_at",
        "evals",
        ["visibility", "created_at"],
        unique=False,
    )
    op.create_table(
        "eval_scores",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("eval_id", sa.Text(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "row_index >= 0",
            name="ck_eval_scores_row_index_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["eval_id"],
            ["evals.id"],
            name="fk_eval_scores_eval_id_evals",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_eval_scores_eval_id"),
        "eval_scores",
        ["eval_id"],
        unique=False,
    )
    op.create_index(
        "ix_eval_scores_eval_id_row_index",
        "eval_scores",
        ["eval_id", "row_index"],
        unique=False,
    )
    op.create_index(
        "ix_eval_scores_model_id",
        "eval_scores",
        ["model_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index("ix_eval_scores_model_id", table_name="eval_scores")
    op.drop_index("ix_eval_scores_eval_id_row_index", table_name="eval_scores")
    op.drop_index(op.f("ix_eval_scores_eval_id"), table_name="eval_scores")
    op.drop_table("eval_scores")
    op.drop_index("ix_evals_visibility_created_at", table_name="evals")
    op.drop_index("ix_evals_organization_id_created_at", table_name="evals")
    op.drop_index(op.f("ix_evals_organization_id"), table_name="evals")
    op.drop_index(op.f("ix_evals_created_by_user_id"), table_name="evals")
    op.drop_table("evals")
