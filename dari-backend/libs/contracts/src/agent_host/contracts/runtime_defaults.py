"""Shared runtime timeout defaults for API and worker services."""

from __future__ import annotations

# How long the Temporal session workflow stays alive waiting for another message.
DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS = 60 * 60

# How long an idle provider sandbox is allowed to live before the provider expires it.
DEFAULT_SANDBOX_TIMEOUT_SECONDS = 5 * 60
