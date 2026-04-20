"""Observability helpers shared across Agent Host services."""

from agent_host.observability.sentry import init_sentry

__all__ = ["init_sentry"]
