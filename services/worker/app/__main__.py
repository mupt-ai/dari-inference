"""Convenience entrypoint for running the worker as a Python module."""

from __future__ import annotations

import asyncio

from app.worker import main


if __name__ == "__main__":
    asyncio.run(main())
