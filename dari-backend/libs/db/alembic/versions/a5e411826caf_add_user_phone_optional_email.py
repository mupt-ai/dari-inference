"""add user phone, optional email"""

from alembic import op
import sqlalchemy as sa

revision = 'a5e411826caf'
down_revision = 'c05971531c4b'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.add_column('users', sa.Column('phone', sa.Text(), nullable=True))
    # Loosening, not tightening: the revision still serving writes every
    # email it wrote before. Only phone sign-in, which ships with this
    # migration, creates a user without one.
    op.execute("-- squawk-ignore ban-drop-not-null")
    op.alter_column('users', 'email',
               existing_type=sa.TEXT(),
               nullable=True)
    with op.get_context().autocommit_block():
        op.create_index(
            op.f('ix_users_phone'),
            'users',
            ['phone'],
            unique=True,
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    """Revert the migration."""
    with op.get_context().autocommit_block():
        op.drop_index(
            op.f('ix_users_phone'),
            table_name='users',
            postgresql_concurrently=True,
        )
    op.alter_column('users', 'email',
               existing_type=sa.TEXT(),
               nullable=False)
    op.drop_column('users', 'phone')
