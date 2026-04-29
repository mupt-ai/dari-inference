# Session Worker

`services/worker` runs the Python Temporal session worker for Agent Host. It owns the
session workflow orchestration and the host-side activities that touch platform
state or external execution boundaries.

The deterministic Pi workflow kernel now runs in the separate
`services/pi-worker` TypeScript PI kernel worker. The Python session worker keeps orchestration,
message persistence, provider calls, compaction calls, and sandbox tool
execution on its side of the boundary.

The session worker no longer embeds the old Python PI runtime. It is now a
plain Python worker image with no `pi-mono` build context and no GitHub package
token requirement.

## Local build

```bash
docker compose build session-worker
docker compose up --build
```

This boots the full local stack with a shared filesystem-backed object store
between the API and worker services, so source snapshots and uploaded files
survive service restarts inside Docker. PI workflow snapshots are stored
separately by `services/pi-worker` in its own local filesystem volume.
