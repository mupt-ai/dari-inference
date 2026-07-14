# Snapshot runner

`run:snapshot-task` is a lower-level utility for running plain shell steps in one
persistent sandbox. It does not call a model. Use it to validate an image, build
reproducible checkpoints, or inspect how state changes between commands.

The runner creates one sandbox from either a container image or an existing
snapshot, keeps it alive across all steps, and snapshots the filesystem after
each successful step. State carries forward without recreating or re-uploading
the environment.

## Start from a container image

```bash
bun run run:snapshot-task -- \
  --image python:3.11-slim \
  --workdir /root \
  --setup "pip install requests" \
  --step "python -c 'import requests; print(requests.__version__)'" \
  --step "python -m compileall ." \
  --out-dir runs/snapshot-example
```

`--setup` and `--step` may be repeated. Setup commands run first, but both are
recorded as ordered steps and use the same timeout and snapshot behavior.

## Start from a previous snapshot

Pass exactly one start state: `--image` or `--from-snapshot`.

```bash
bun run run:snapshot-task -- \
  --from-snapshot im-abc123 \
  --step "pytest -x" \
  --out-dir runs/snapshot-from-checkpoint
```

Every snapshot ID in a successful run can seed a later run this way, subject to
the snapshot provider’s retention policy.

## Inspect a live sandbox

By default, the sandbox is terminated once when the run completes or fails. To
leave it running for manual inspection:

```bash
bun run run:snapshot-task -- \
  --image python:3.11-slim \
  --step "python -V" \
  --out-dir runs/snapshot-inspect \
  --keep-sandbox-open
```

The sandbox ID and retention note are printed and written to `sandbox.json`.
The provider session timeout still reclaims it eventually. If a completed
step’s snapshot fails, the runner also preserves the sandbox because it may be
the only remaining copy of that state.

## Output files

The output directory is written incrementally so partial progress survives a
failure:

- `snapshots.jsonl` records each snapshot’s order, step index, step name, and
  snapshot ID.
- `steps.jsonl` records started, completed, and failed events.
- `steps/step-<nnn>-<name>/` contains stdout and stderr for each command.
- `sandbox.json` records the sandbox ID and actual cleanup outcome.

Snapshots are taken after every successful step. Pass `--no-step-snapshots` to
disable them.

## Timeouts and provider options

Each step defaults to the sandbox operation timeout, which defaults to 10
minutes. Set `--step-timeout-ms <n>` for a smaller per-step bound. It may not
exceed `--operation-timeout-ms <n>`; raise the operation timeout as well for
long commands.

Modal is currently the only sandbox provider and is the default. Common Modal
overrides are `--modal-app`, `--modal-environment`, `--modal-timeout-ms`,
`--modal-idle-timeout-ms`, and `--snapshot-ttl-ms`.

Snapshot-task runs incur sandbox cost but no inference cost.
