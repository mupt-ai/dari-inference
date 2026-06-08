"""add router eval imports"""

from alembic import op
import sqlalchemy as sa

revision = "0c3e1f5a9b7d"
down_revision = "fb89f1ce6e29"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table(
        "model_router_eval_imports",
        sa.Column("router_id", sa.Text(), nullable=False),
        sa.Column("eval_id", sa.Text(), nullable=False),
        sa.Column("row_index", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "row_index >= 0",
            name="ck_model_router_eval_imports_row_index_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["eval_id"],
            ["evals.id"],
            name="fk_model_router_eval_imports_eval_id_evals",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["router_id"],
            ["model_routers.id"],
            name="fk_model_router_eval_imports_router_id_model_routers",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("router_id", "eval_id"),
        sa.UniqueConstraint(
            "router_id",
            "row_index",
            name="uq_model_router_eval_imports_router_id_row_index",
        ),
    )
    op.create_index(
        "ix_model_router_eval_imports_eval_id",
        "model_router_eval_imports",
        ["eval_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "ix_model_router_eval_imports_eval_id",
        table_name="model_router_eval_imports",
    )
    op.drop_table("model_router_eval_imports")
