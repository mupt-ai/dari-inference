"""Convenience entrypoint for running the API as a Python module."""

from __future__ import annotations

import uvicorn

from app.settings import get_settings


def main() -> None:
    """Run the API service with local defaults."""
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.app_env == "dev",
        access_log=False,
    )


if __name__ == "__main__":
    main()
