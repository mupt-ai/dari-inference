"""drop redundant eval fields"""

from alembic import op
import sqlalchemy as sa

revision = "a71e4c29d503"
down_revision = "099c21c01097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.execute(
        """
        UPDATE eval_scores
        SET metadata_json = metadata_json - 'benchmark_id'
        WHERE
            metadata_json ->> 'public_benchmark' = 'true'
            AND metadata_json ? 'benchmark_id'
        """
    )
    op.drop_index("ix_evals_visibility_created_at", table_name="evals")
    op.drop_constraint(
        "ck_evals_visibility_organization_consistency",
        "evals",
        type_="check",
    )
    op.drop_constraint("ck_evals_visibility_values", "evals", type_="check")
    op.drop_constraint("ck_evals_source_kind_values", "evals", type_="check")
    op.drop_column("evals", "visibility")
    op.drop_column("evals", "source_kind")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column("evals", sa.Column("visibility", sa.Text(), nullable=True))
    op.add_column("evals", sa.Column("source_kind", sa.Text(), nullable=True))
    op.execute(
        """
        UPDATE evals
        SET
            visibility = CASE
                WHEN organization_id IS NULL THEN 'global'
                ELSE 'organization'
            END,
            source_kind = CASE
                WHEN organization_id IS NULL THEN 'dari_curated'
                ELSE 'user_upload'
            END
        """
    )
    op.alter_column("evals", "visibility", nullable=False)
    op.alter_column("evals", "source_kind", nullable=False)
    op.create_check_constraint(
        "ck_evals_visibility_values",
        "evals",
        "visibility in ('global', 'organization')",
    )
    op.create_check_constraint(
        "ck_evals_source_kind_values",
        "evals",
        "source_kind in ('dari_curated', 'user_upload')",
    )
    op.create_check_constraint(
        "ck_evals_visibility_organization_consistency",
        "evals",
        "(visibility = 'global' and organization_id is null) or "
        "(visibility = 'organization' and organization_id is not null)",
    )
    op.create_index(
        "ix_evals_visibility_created_at",
        "evals",
        ["visibility", "created_at"],
        unique=False,
    )
    op.execute(
        """
        UPDATE eval_scores
        SET metadata_json = metadata_json || jsonb_build_object(
            'benchmark_id',
            eval_id
        )
        WHERE metadata_json ->> 'public_benchmark' = 'true'
        """
    )
