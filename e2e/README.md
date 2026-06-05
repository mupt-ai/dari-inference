# Dari end-to-end tests

This e2e suite runs deterministic public workflows through the real Dari CLI, API, Temporal worker, session runtime, and Docker Compose stack. The runner and webhook receiver are Go programs. JavaScript appears only where the exercised Dari/Pi runtime expects JavaScript modules: the fake `pi-ai` provider and the bundled Pi extension fixture.

## What It Covers

- CLI init, deploy, redeploy, and deploy of a public example bundle.
- Agent list, version, and source-bundle inspection.
- CLI session reference resolution by agent/session name and `--stdin` sends.
- Direct API idempotency, message ordering, validation errors, and documented error shapes.
- Session create, get, send, events, SSE replay, transcript, message list, and message get.
- Runtime options documented by the CLI and docs: session secrets, LLM selection, LLM API key override, and internet access.
- File upload and message file references.
- Workspace archive download and path boundary validation.
- Built-in tools, Dari-executed custom tools, skills, extensions, and external tools.
- Custom runtime server harness deploy/run, sandbox-local server startup, local port mapping,
  server-visible built-in tools and skills, assistant output, and runtime state
  across multiple turns.
- Bundle validation failures for invalid manifests, built-ins, extensions, and external-tool schemas.
- Webhook CRUD and signed webhook delivery, including event subscriptions, payload shape, headers, HMAC verification, `submit_url`, result submission, retry idempotency, session resume, and session/batch lifecycle events.
- External tool flow without a webhook, including success and `is_error: true` result submission.

The suite uses `ALLOW_TEST_API_KEYS=true`, an isolated CLI config directory, a unique Compose project name, and test-only fake provider fixtures mounted by `e2e/compose.e2e.yml`. Production/runtime code does not use the fake provider unless the e2e Compose override explicitly supplies it.

## Run Locally

Prerequisites:

- Docker with `docker compose`
- Go, for building `dari-cli`
- Node.js with npm, for validating public TypeScript example bundles. If `tsx` is not already on `PATH` and Node cannot run `--experimental-strip-types`, the script installs pinned `tsx@4.20.6` into the e2e temp directory.

Run from the monorepo root:

```bash
bash e2e/scripts/run.sh
```

The runner:

- creates a unique `COMPOSE_PROJECT_NAME` unless you provide one
- builds the local Dari CLI into a temp directory
- starts `compose.yml` with `e2e/compose.e2e.yml`
- discovers API, worker, and webhook receiver ports with `docker compose port`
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

External examples that require live third-party credentials live in `e2e/tests.external.txt`. To run the Claude Agent SDK custom runtime server example against E2B and Anthropic:

```bash
E2E_TEST_LIST="$PWD/e2e/tests.external.txt" \
E2E_RUN_CLAUDE_AGENT_SDK_E2B=1 \
E2E_SESSION_SANDBOX_BACKEND=e2b \
E2E_PREPARED_RUNTIME_BUILDER_BACKEND=e2b \
E2B_API_KEY=... \
ANTHROPIC_API_KEY=... \
bash e2e/scripts/run.sh
```
