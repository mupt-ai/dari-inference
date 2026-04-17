"""Start-to-close and schedule-to-close durations for session workflow activities."""

from __future__ import annotations

from datetime import timedelta

CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(minutes=30)
PERSIST_ACTIVITY_TIMEOUT = timedelta(seconds=30)
