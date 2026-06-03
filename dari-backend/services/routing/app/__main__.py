"""Convenience entrypoint for running the Dari routing service."""

from __future__ import annotations

import uvicorn

from app.logging import configure_logging
from app.settings import get_settings


def main() -> None:
    """Run the routing service with local defaults."""
    settings = get_settings()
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
