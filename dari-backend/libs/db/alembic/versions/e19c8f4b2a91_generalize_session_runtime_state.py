"""generalize session runtime state"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e19c8f4b2a91"
down_revision = "424970914ff4"
branch_labels = None
depends_on = None

JSON_TYPE = postgresql.JSONB().with_variant(sa.JSON(), "sqlite")


def upgrade() -> None:
    """Apply the migration."""
    with op.batch_alter_table("session_runtime_states") as batch_op:
        batch_op.drop_constraint(
            "ck_session_runtime_states_runtime_kind_non_empty",
            type_="check",
        )
        batch_op.alter_column("runtime_kind", new_column_name="harness_kind")
        batch_op.alter_column("snapshot_bucket", new_column_name="state_bucket")
        batch_op.alter_column(
            "snapshot_object_key",
            new_column_name="state_object_key",
        )
        batch_op.add_column(
            sa.Column(
                "state_schema_version",
                sa.Integer(),
                server_default=sa.text("1"),
                nullable=False,
            )
        )
        batch_op.add_column(sa.Column("state_json", JSON_TYPE, nullable=True))
        batch_op.create_check_constraint(
            "ck_session_runtime_states_harness_kind_non_empty",
            "harness_kind <> ''",
        )


def downgrade() -> None:
    """Revert the migration."""
    with op.batch_alter_table("session_runtime_states") as batch_op:
        batch_op.drop_constraint(
            "ck_session_runtime_states_harness_kind_non_empty",
            type_="check",
        )
        batch_op.drop_column("state_json")
        batch_op.drop_column("state_schema_version")
        batch_op.alter_column("state_object_key", new_column_name="snapshot_object_key")
        batch_op.alter_column("state_bucket", new_column_name="snapshot_bucket")
        batch_op.alter_column("harness_kind", new_column_name="runtime_kind")
        batch_op.create_check_constraint(
            "ck_session_runtime_states_runtime_kind_non_empty",
            "runtime_kind <> ''",
        )
