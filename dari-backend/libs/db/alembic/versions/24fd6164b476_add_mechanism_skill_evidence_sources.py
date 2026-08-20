"""add mechanism skill evidence sources"""

from alembic import op
import sqlalchemy as sa

revision = "24fd6164b476"
down_revision = "2d7cd679e9ae"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Apply the migration."""
    op.drop_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        type_="check",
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
    op.create_index(
        "ix_routing_tool_skill_events_type_observed_name",
        "routing_tool_skill_events",
        ["event_type", "observed_name"],
        unique=False,
    )


def downgrade() -> None:
    """Revert the migration."""
    op.drop_index(
        "ix_routing_tool_skill_events_type_observed_name",
        table_name="routing_tool_skill_events",
    )
    op.execute(
        sa.text(
            "UPDATE routing_tool_skill_events SET evidence_source = CASE "
            "WHEN evidence_source = 'skill_content_injection' "
            "THEN 'codex_explicit_injection' "
            "WHEN evidence_source = 'skill_tool_activation' "
            "THEN 'anthropic_skill_activation' "
            "WHEN evidence_source = 'skill_command_expansion' "
            "AND capability_id LIKE 'claude:%' "
            "THEN 'anthropic_skill_activation' "
            "WHEN evidence_source = 'skill_command_expansion' "
            "THEN 'chat_skill_loader_tool' "
            "ELSE evidence_source END"
        )
    )
    op.drop_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_routing_tool_skill_events_source_valid",
        "routing_tool_skill_events",
        sa.text(
            "evidence_source in ('model_tool_call', 'chat_skill_loader_tool', "
            "'codex_explicit_injection', 'anthropic_skill_activation')"
        ),
    )
