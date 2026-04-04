"""Convenience entrypoint for running the API as a Python module."""

from __future__ import annotations

import uvicorn

from app.logging import configure_logging
from app.settings import get_settings


def main() -> None:
    """Run the API service with local defaults."""
    settings = get_settings()
    configure_logging(settings)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=settings.app_env == "dev",
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
