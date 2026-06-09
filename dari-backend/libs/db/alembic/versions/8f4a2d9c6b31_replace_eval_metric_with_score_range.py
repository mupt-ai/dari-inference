"""replace eval metric metadata with score range"""

from alembic import op
import sqlalchemy as sa

revision = "8f4a2d9c6b31"
down_revision = "2806b99d74dc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    with op.batch_alter_table("evals") as batch_op:
        batch_op.add_column(
            sa.Column("min_score", sa.Float(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("max_score", sa.Float(), nullable=False, server_default="100")
        )

    op.execute(
        sa.text(
            """
            update evals
            set
                min_score = least(0, score_bounds.min_score),
                max_score = greatest(100, score_bounds.max_score)
            from (
                select eval_id, min(score) as min_score, max(score) as max_score
                from eval_scores
                group by eval_id
            ) as score_bounds
            where evals.id = score_bounds.eval_id
            """
        )
    )

    with op.batch_alter_table("evals") as batch_op:
        batch_op.create_check_constraint(
            "ck_evals_score_range_valid", "min_score < max_score"
        )
        batch_op.drop_column("metric_name")
        batch_op.drop_column("metric_unit")
        batch_op.drop_column("higher_is_better")


def downgrade() -> None:
    """Revert the migration."""
    with op.batch_alter_table("evals") as batch_op:
        batch_op.add_column(
            sa.Column("metric_name", sa.Text(), nullable=False, server_default="score")
        )
        batch_op.add_column(sa.Column("metric_unit", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "higher_is_better",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.drop_constraint("ck_evals_score_range_valid", type_="check")
        batch_op.drop_column("max_score")
        batch_op.drop_column("min_score")
