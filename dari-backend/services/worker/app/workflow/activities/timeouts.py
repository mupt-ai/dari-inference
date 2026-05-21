"""Start-to-close and schedule-to-close durations for session workflow activities."""

from __future__ import annotations

from datetime import timedelta

# start_to_close bounds one picked-up activity attempt. Most activities stay
# at or below 60s. Provider calls and sandbox tool calls get longer per-attempt
# windows because large contexts and long-running commands can legitimately take
# minutes.
CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(seconds=60)
PROVIDER_ACTIVITY_TIMEOUT = timedelta(minutes=10)
PROVIDER_ACTIVITY_HEARTBEAT_TIMEOUT = timedelta(seconds=30)
PROVIDER_ACTIVITY_HEARTBEAT_INTERVAL = timedelta(seconds=10)
TOOL_ACTIVITY_TIMEOUT = timedelta(minutes=10)
PERSIST_ACTIVITY_TIMEOUT = timedelta(seconds=30)

# schedule_to_close bounds total wall-clock including queue time and retries.
# Retried activities can exceed one attempt window in total, but each individual
# attempt remains bounded by the start_to_close values above. Provider calls also
# heartbeat so Temporal notices a dead worker before start_to_close expires.
CLAIM_SCHEDULE_TIMEOUT = timedelta(seconds=60)
PREPARE_SCHEDULE_TIMEOUT = timedelta(seconds=60)
PI_SCHEDULE_TIMEOUT = timedelta(seconds=60)
TOOL_SCHEDULE_TIMEOUT = timedelta(minutes=10)
PERSIST_SCHEDULE_TIMEOUT = timedelta(seconds=60)
