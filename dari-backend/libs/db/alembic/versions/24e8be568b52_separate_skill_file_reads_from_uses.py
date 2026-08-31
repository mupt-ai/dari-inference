"""separate skill file reads from uses"""

from alembic import op
import sqlalchemy as sa

revision = "24e8be568b52"
down_revision = "9bd8641fada2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint(
        "ck_routing_tool_skill_events_type_valid",
        "routing_tool_skill_events",
        type_="check",
    )
    op.drop_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_type_valid",
        "routing_tool_skill_events",
        sa.text("event_type in ('tool_call', 'skill_use', 'skill_load')"),
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        sa.text(
            "evidence_source in ('model_tool_call', "
            "'skill_content_injection', 'skill_command_expansion', "
            "'skill_tool_activation', 'skill_file_read')"
        ),
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_load_source_pair",
        "routing_tool_skill_events",
        sa.text("(event_type = 'skill_load') = (evidence_source = 'skill_file_read')"),
    )


def downgrade() -> None:
    """Revert the migration."""
    op.execute(
        sa.text(
            "DELETE FROM routing_tool_skill_events "
            "WHERE event_type = 'skill_load' "
            "OR evidence_source = 'skill_file_read'"
        )
    )
    op.drop_constraint(
        "ck_routing_tool_skill_events_load_source_pair",
        "routing_tool_skill_events",
        type_="check",
    )
    op.drop_constraint(
        "ck_routing_tool_skill_events_type_valid",
        "routing_tool_skill_events",
        type_="check",
    )
    op.drop_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_type_valid",
        "routing_tool_skill_events",
        sa.text("event_type in ('tool_call', 'skill_use')"),
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        sa.text(
            "evidence_source in ('model_tool_call', "
            "'skill_content_injection', 'skill_command_expansion', "
            "'skill_tool_activation')"
        ),
    )
