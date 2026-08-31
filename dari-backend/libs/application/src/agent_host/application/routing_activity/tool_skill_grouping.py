"""Shared database grouping semantics for tool and skill activity."""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm.attributes import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from agent_host.db import RoutingToolSkillEvent

from .tool_skill_types import ToolSkillMode


def tool_skill_event_types(mode: ToolSkillMode) -> tuple[str, ...]:
    return ("tool_call",) if mode == "tools" else ("skill_use", "skill_load")


def tool_skill_group_column(mode: ToolSkillMode) -> InstrumentedAttribute[str]:
    if mode == "tools":
        return RoutingToolSkillEvent.capability_id
    if mode == "skills":
        return RoutingToolSkillEvent.observed_name
    raise ValueError(f"Unsupported tool or skill mode: {mode}")


def tool_skill_usage_count(mode: ToolSkillMode) -> ColumnElement[int]:
    event_type = "tool_call" if mode == "tools" else "skill_use"
    return func.count(RoutingToolSkillEvent.id).filter(
        RoutingToolSkillEvent.event_type == event_type
    )


def skill_file_read_count() -> ColumnElement[int]:
    return func.count(RoutingToolSkillEvent.id).filter(
        RoutingToolSkillEvent.event_type == "skill_load"
    )
