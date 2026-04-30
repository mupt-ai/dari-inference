# Session Worker

`services/worker` runs the Python Temporal session worker for Agent Host. It owns the
session workflow orchestration and the host-side activities that touch platform
state or external execution boundaries.

The deterministic Pi child workflow runs in the separate `services/pi-worker`
TypeScript workflow worker. Native Pi initialization and stepping are scheduled
back to this Python worker and executed inside the session sandbox, keeping
project extension code out of the trusted workflow worker process.

The development image uses `PI_MONO_PATH` to pack the local Pi SDK into
`/opt/dari-pi-sdk` for local `SESSION_SANDBOX_BACKEND=local` runs. Remote
sandbox images should provide native Pi through their normal Node module
resolution path or through `PI_SDK_IMPORT`.

## Local build

```bash
docker compose build session-worker
docker compose up --build
```

This boots the full local stack with a shared filesystem-backed object store
between the API and worker services, so source snapshots, uploaded files, and PI
workflow snapshots survive service restarts inside Docker.
