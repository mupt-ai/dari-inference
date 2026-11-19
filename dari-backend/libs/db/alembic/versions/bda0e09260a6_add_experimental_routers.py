"""add experimental routers"""

from alembic import op
import sqlalchemy as sa

revision = "bda0e09260a6"
down_revision = "6b9482426746"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.create_table('experimental_routers',
    sa.Column('flag', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('allow_byok', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('allow_managed', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('source_router_id', sa.Text(), nullable=False),
    sa.Column('published_by_user_id', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['published_by_user_id'], ['users.id'], name='fk_experimental_routers_published_by_user_id_users', ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_router_id'], ['model_routers.id'], name='fk_experimental_routers_source_router_id_model_routers', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('flag')
    )
    op.create_index(op.f('ix_experimental_routers_published_by_user_id'), 'experimental_routers', ['published_by_user_id'], unique=False)
    op.create_index(op.f('ix_experimental_routers_source_router_id'), 'experimental_routers', ['source_router_id'], unique=False)


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(op.f('ix_experimental_routers_source_router_id'), table_name='experimental_routers')
    op.drop_index(op.f('ix_experimental_routers_published_by_user_id'), table_name='experimental_routers')
    op.drop_table('experimental_routers')
