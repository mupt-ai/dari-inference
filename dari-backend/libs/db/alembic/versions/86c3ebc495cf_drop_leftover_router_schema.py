"""drop model_router_eval_imports and the old router fallback columns (contract)

Contract half of two earlier releases:
- model_router_eval_imports lost its SQLAlchemy mapping in #1008, first
  released in v1.0.252.
- model_routers.model_fallback_enabled and
  fallback_requires_different_provider lost their mapping and diagnostics view
  references in #1070 (migration 7c1d4e9a2b60), first released in v1.0.267.

diagnostics.model_router_eval_imports is dropped first because it depends on
the table. No running code reads that view: the table's mapping left in
v1.0.252 (#1008), and the view only serves people reading diagnostics.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "86c3ebc495cf"
down_revision = "4b512a0403fd"
branch_labels = None
depends_on = None

READER_ROLE = "agent_host_human_diagnostics_reader"


def upgrade() -> None:
    """Apply the migration."""
    op.execute("DROP VIEW diagnostics.model_router_eval_imports")
    op.drop_index(op.f("ix_model_router_eval_imports_eval_id"), table_name="model_router_eval_imports")
    # Mapping removed in #1008, released in v1.0.252.
    op.execute("-- squawk-ignore ban-drop-table")
    op.drop_table("model_router_eval_imports")
    # Mapping and diagnostics references removed in #1070, released in v1.0.267.
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "model_fallback_enabled")
    # Mapping and diagnostics references removed in #1070, released in v1.0.267.
    op.execute("-- squawk-ignore ban-drop-column")
    op.drop_column("model_routers", "fallback_requires_different_provider")


def downgrade() -> None:
    """Revert the migration."""
    op.add_column('model_routers', sa.Column('fallback_requires_different_provider', sa.BOOLEAN(), server_default=sa.text('true'), autoincrement=False, nullable=False))
    op.add_column('model_routers', sa.Column('model_fallback_enabled', sa.BOOLEAN(), server_default=sa.text('true'), autoincrement=False, nullable=False))
    op.create_table('model_router_eval_imports',
    sa.Column('router_id', sa.TEXT(), autoincrement=False, nullable=False),
    sa.Column('eval_id', sa.TEXT(), autoincrement=False, nullable=False),
    sa.Column('row_index', sa.INTEGER(), autoincrement=False, nullable=False),
    sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.text('now()'), autoincrement=False, nullable=False),
    sa.CheckConstraint('row_index >= 0', name=op.f('ck_model_router_eval_imports_row_index_nonnegative')),
    sa.ForeignKeyConstraint(['eval_id'], ['evals.id'], name=op.f('fk_model_router_eval_imports_eval_id_evals'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['router_id'], ['model_routers.id'], name=op.f('fk_model_router_eval_imports_router_id_model_routers'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('router_id', 'eval_id', name=op.f('model_router_eval_imports_pkey')),
    sa.UniqueConstraint('router_id', 'row_index', name=op.f('uq_model_router_eval_imports_router_id_row_index'), postgresql_include=[], postgresql_nulls_not_distinct=False)
    )
    op.create_index(op.f('ix_model_router_eval_imports_eval_id'), 'model_router_eval_imports', ['eval_id'], unique=False)
    op.execute(
        "CREATE VIEW diagnostics.model_router_eval_imports "
        "WITH (security_barrier = true) AS "
        "SELECT router_id, eval_id, row_index, created_at FROM public.model_router_eval_imports"
    )
    op.execute(f"GRANT SELECT ON diagnostics.model_router_eval_imports TO {READER_ROLE}")
