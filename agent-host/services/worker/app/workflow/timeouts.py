"""Start-to-close and schedule-to-close durations for session workflow activities."""

from __future__ import annotations

from datetime import timedelta

# start_to_close bounds the active run of a picked-up activity task.
CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(minutes=30)
PERSIST_ACTIVITY_TIMEOUT = timedelta(seconds=30)

# schedule_to_close bounds total wall-clock including queue time on a dead
# worker. Set to 2x start_to_close so one failed attempt leaves headroom
# for one retry before we give up on the turn.
CLAIM_SCHEDULE_TIMEOUT = timedelta(seconds=60)
PREPARE_SCHEDULE_TIMEOUT = timedelta(seconds=60)
PI_SCHEDULE_TIMEOUT = timedelta(minutes=60)
PERSIST_SCHEDULE_TIMEOUT = timedelta(seconds=60)
