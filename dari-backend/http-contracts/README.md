# HTTP contract snapshots

These tests exercise the public Dari HTTP API against a running backend and compare normalized request/response transcripts with checked-in contract snapshot files under `testdata/`.

They are snapshot-style contract tests. Avoid calling them only "golden tests" in code or docs; the important behavior is that they lock the public HTTP contract after normalizing volatile values like IDs, timestamps, and upload URLs.

## Auth

The live API contract tests are behind the `contract` build tag so ordinary `go test ./...` runs only unit tests and does not mutate a backend.

Set `DARI_API_URL` and use `-tags contract` to run the live contract tests. Requests use bearer API-key auth:

```bash
DARI_API_URL=http://127.0.0.1:8080 go test -tags contract ./...
```

If `DARI_API_KEY` is unset, the tests generate a unique test key for the run. That requires the API to be configured with `ALLOW_TEST_API_KEYS=true`.

For cross-principal error contracts, set `DARI_OTHER_API_KEY`, or run with test keys enabled and without an explicit `DARI_API_KEY` so the tests can generate a second key.

## Updating snapshots

Only update snapshots for intentional public API contract changes:

```bash
UPDATE_CONTRACT_SNAPSHOTS=1 DARI_API_URL=http://127.0.0.1:8080 go test -tags contract ./...
```
