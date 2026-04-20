"""Convenience entrypoint for running the API as a Python module."""

from __future__ import annotations

import uvicorn

from agent_host.observability import init_sentry

from app.logging import configure_logging
from app.settings import get_settings


def main() -> None:
    """Run the API service with local defaults."""
    settings = get_settings()
    init_sentry(
        dsn=settings.sentry_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
        service="api",
        traces_sample_rate=settings.sentry_traces_sample_rate,
    )
    configure_logging(settings)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
