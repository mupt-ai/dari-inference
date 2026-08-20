"""Shared database grouping semantics for tool and skill activity."""

from __future__ import annotations

from sqlalchemy.orm.attributes import InstrumentedAttribute

from agent_host.db import RoutingToolSkillEvent


def tool_skill_group_column(event_type: str) -> InstrumentedAttribute[str]:
    if event_type == "tool_call":
        return RoutingToolSkillEvent.capability_id
    if event_type == "skill_use":
        return RoutingToolSkillEvent.observed_name
    raise ValueError(f"Unsupported tool or skill event type: {event_type}")
