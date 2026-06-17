# Dari end-to-end tests

This e2e suite runs a deterministic hosted Flue project through the real Dari CLI, API, TypeScript Flue worker, routing backend, and Docker Compose stack. The runner is a Go program; the exercised agent fixture is a regular TypeScript Flue project.

## What It Covers

- CLI deploy of a Flue project bundle.
- Agent list, version, and source-bundle inspection.
- Session create, send, events, transcript, message list, and message get.
- Flue runtime execution with durable session state across multiple turns.

The suite uses `ALLOW_TEST_API_KEYS=true`, an isolated CLI config directory, a unique Compose project name, and local Compose services only.

## Run Locally

Prerequisites:

- Docker with `docker compose`
- Go, for building `dari-cli`
- Node.js with npm, for validating TypeScript bundles. If `tsx` is not already on `PATH` and Node cannot run `--experimental-strip-types`, the script installs pinned `tsx@4.20.6` into the e2e temp directory.

Run from the monorepo root:

```bash
bash e2e/scripts/run.sh
```

The runner:

- creates a unique `COMPOSE_PROJECT_NAME` unless you provide one
- builds the local Dari CLI into a temp directory
- starts `compose.yml` with `e2e/compose.e2e.yml`
- discovers the API port with `docker compose port`
- exports `DARI_API_URL` and `DARI_API_KEY` for the tests
- runs the Go e2e tests listed in `e2e/tests.txt`
- dumps service logs if a test fails
- always runs `docker compose down -v --remove-orphans` on exit

To inspect generated test artifacts after a failure:

```bash
E2E_KEEP_TMP=1 bash e2e/scripts/run.sh
```

The temp directory path is printed when `E2E_KEEP_TMP=1`.

## Test List

`e2e/tests.txt` is the canonical list of deterministic e2e tests. Each entry maps to a Go test case in `e2e/cmd/e2e` and covers one public workflow surface. Add a new test ID there when a new executable public workflow needs deterministic e2e coverage.
