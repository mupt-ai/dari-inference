# Collecting SWE-bench trajectories

This guide covers the built-in SWE-bench Verified workflow. For custom tasks,
start with the [task bundle guide](task-bundles.md); the baseline and fork
semantics are the same.

A SWE-bench task is an issue statement paired with a repository at a fixed base
commit and a benchmark test specification. The agent edits the checkout, and
the official verifier checks whether the resulting patch resolves the issue
without breaking required existing behavior. SWE-bench Verified is the curated
subset used by default.

Collection has two separate phases. The baseline phase records one designated
model trajectory and a sandbox snapshot after every completed agent turn. The
fork phase restores each selected pre-turn snapshot, switches to one candidate,
and lets that candidate own the rest of the trajectory. Keeping the phases
separate makes expensive runs resumable and allows the same baseline to be
reused with different candidate sets.

The built-in coding agent receives the fixed system instructions below, the task
bundle’s prompt, and `read`, `write`, `edit`, and `bash` tools scoped to the
sandbox workdir:

```text
You are a careful coding agent running in an isolated sandbox.
Work in the configured repository directory.
Make only the changes needed to satisfy the user's request.
Use shell and file tools when useful, and run targeted validation when practical.
```

A trajectory ends when the model responds without another tool call. The CLIs
do not expose flags to replace the system prompt or tool set; customize the task
prompt through its bundle. Each compressed context artifact records the exact
system prompt, visible messages, and tool definitions used for that turn.

## Prerequisites and authentication

Install the JavaScript dependencies with `bun install`. Modal can read its
credentials from `~/.modal.toml`, created by `modal setup`, or from environment
variables:

```bash
export MODAL_TOKEN_ID="..."
export MODAL_TOKEN_SECRET="..."
```

Inference supports Fireworks, OpenAI, and Anthropic. Set only the keys you need:

```bash
export FIREWORKS_API_KEY="..."
export OPENAI_API_KEY="..."
export ANTHROPIC_API_KEY="..."
# ANTHROPIC_OAUTH_TOKEN is also accepted and takes precedence.
```

Model specs use `provider/model` followed by an optional thinking level, for
example `fireworks/deepseek-v4-pro:high`, `openai/gpt-5.5:xhigh`, or
`anthropic/claude-opus-4-5`. Accepted levels are `off`, `minimal`, `low`,
`medium`, `high`, and `xhigh`; omitted levels default to `xhigh`. A level controls
the reasoning effort requested from the provider, but not every provider/model
combination necessarily supports every level. OpenAI and Anthropic IDs are
passed through as written. Fireworks accepts full model IDs and these short
aliases:

- `fireworks/deepseek-v4-pro`
- `fireworks/deepseek-v4-flash`
- `fireworks/glm-5p2`

Custom inference endpoints are not supported, and there is currently no model
catalog command. Confirm model IDs and supported reasoning levels with the
provider before launching a batch.

## 1. Collect baselines

The baseline command fetches selected SWE-bench Verified rows, uses the official
prebuilt image for each task, and gives every task to the designated best model.
For example, this runs the first 100 tasks with up to eight task trajectories in
flight:

```bash
bun run collect:swebench-baselines -- \
  --limit 100 \
  --best-model fireworks/deepseek-v4-pro:high \
  --task-concurrency 8 \
  --out-dir runs/swebench-first100
```

`--best-model` is an experiment choice, not a rank the harness verifies. Pick a
config likely to produce useful, sufficiently long trajectories and include its
cost/reliability rationale with the run metadata. A weak baseline can still be
graded and forked, but its states may be less informative.

The default selection is one task from the start of the dataset. Select work in
one of these ways:

- `--instance-id <id>` selects a specific task and may be repeated or passed a
  comma-separated list.
- `--instances-file <path>` reads task IDs from a newline-delimited file.
  Blank lines and lines beginning with `#` are ignored.
- `--offset <n> --limit <n>` selects a dataset slice.

The default turn limit is 200. Override it with `--max-turns <n>`. A baseline is
complete only when its trajectory completes and the recognized SWE-bench grader
produces a boolean pass/fail result. This is what the artifacts call an
**authoritative** result: a completed path with `test.passed: true` or `false`,
not a timeout, model error, verifier infrastructure error, or unparsed log.
Reaching the turn limit without that result leaves the task incomplete.

A baseline does not need to pass to be useful. Its graded trajectory supplies
the states to fork; a candidate may still solve the task from one of those
states. If no candidate passes, the resulting decisions are marked
`all_failed` rather than used for standard SFT. The task completion marker also
stores a hash of the generated verifier; reverification reuses results only when
the current official test-command hash matches.

`--task-concurrency <n>` controls how many task baselines run at once. Each
active task consumes a live sandbox and model calls, so raise it deliberately.
Interactive terminal sessions show a live status panel. Use `--no-progress`
for append-only logs or `--verbose` for full failure stacks.

### Resume an interrupted baseline batch

Run the same command again with the same `--out-dir`. Completed tasks are
skipped, while interrupted tasks resume from their recorded trajectory state
when possible. Pass `--rerun-completed` only when completed work should be run
again.

The SWE-bench adapter caches each task’s root snapshot in
`.swebench-snapshot-cache.json` under the batch directory. Cache keys include
the repository state, task prompt, sandbox configuration, and agent
instructions.

By default, the adapter removes replaceable preparation scratch after a
baseline completes but keeps `result/debug/`, which is needed to plan and
restore forks. Pass `--keep-debug-artifacts` to retain the adapter scratch as
well.

### Validate setup without model inference

Use `--setup-only` with a narrow selection to check that the official image can
be started and snapshotted without launching an agent trajectory:

```bash
bun run collect:swebench-baselines -- \
  --instance-id astropy__astropy-12907 \
  --best-model fireworks/deepseek-v4-flash:high \
  --setup-only \
  --out-dir runs/astropy-setup-check
```

A best-model value is still required because the output is a resumable baseline
batch, but setup-only mode does not call it.

## 2. Audit baselines

Audit a batch before starting forks:

```bash
bun run audit:swebench-run -- \
  --run-dir runs/swebench-first100 \
  --require-clean
```

The audit checks for incomplete paths, missing authoritative verifier booleans,
unresolved recheck errors, unfinished retry jobs, and known poisoned verifier
logs. A poisoned log is one that looks graded but proves the wrong harness ran;
the current signatures detect Django tasks accidentally run through pytest or
parsed as pytest instead of Django’s unittest runner. `--require-clean` exits
nonzero when any of those conditions remain.

For repair planning, add `--write-retry-lists`. The audit writes a health report
and selectors for rows that need verifier rechecks or fresh model generation.
Use `--out-dir` to put those reports somewhere other than the run directory.

## 3. Collect suffix-owner forks

Run forks only after every selected baseline is complete. Candidate order is
your passing-model preference, typically cheapest/weakest first:

```bash
bun run collect:swebench-forks -- \
  --run-dir runs/swebench-first100 \
  --models fireworks/deepseek-v4-flash:high,fireworks/glm-5p2:high,fireworks/deepseek-v4-pro:high \
  --sandbox-concurrency 8
```

The baseline best model is appended to the candidate set if it is missing.
Model order is a user-defined preference policy: the tool does not measure which
model is intrinsically weaker or cheaper. Decide whether cost, latency, or
another constraint determines your order before collection; the first passing
config in that final order becomes the label.

For each selected baseline turn and model, the collector restores the exact
pre-turn filesystem snapshot and transcript state, including the system prompt,
message/tool-result history, and tool definitions visible at that boundary. It
does not expose other candidates’ outcomes or labels. The candidate then handles
the complete remaining suffix, and the official verifier runs against its final
snapshot. Provider-side transient state is not stored in the artifact, but
keeping one owner for later suffix calls allows that owner to reuse a stable
prompt prefix.

Turn numbers in commands and artifacts are **one-indexed**: `turn: 1` is the
first baseline model call. A fork inherits the baseline prefix depth and can run
until the batch’s original `--max-turns` depth; it does not receive a fresh full
turn budget. For example, a turn-3 fork under `--max-turns 10` can add at most
eight candidate turns. The collector derives `decisions.jsonl` by choosing the
first passing candidate in model order.

`--sandbox-concurrency <n>` is a global limit across all tasks. To reduce work,
use `--fork-sample-pct <0-100>` for deterministic hash-based turn sampling. To
backfill exact decision points, pass a JSONL file to `--forks-file`:

```json
{"taskId":"pallets__flask-5014","turn":3}
```

You can narrow an existing batch with repeated `--instance-id` values or an
`--instances-file`. Re-running the same command reuses completed forks; pass
`--rerun-completed` to force them to run again.

Debug traces remain after fork collection by default, which makes later fork
passes inexpensive to plan. Pass `--prune-debug-artifacts` only when no more
fork or audit work will need those traces. See [run artifacts](run-artifacts.md)
for the exact output contract.

There is no built-in price estimator because provider prices and suffix lengths
vary. A full pass over a `T`-turn baseline and `M` candidates plans at most
`T × M` suffixes, and each suffix can make multiple model calls within the
remaining turn budget. Before scaling, use `--setup-only`, collect one baseline,
inspect turn counts and `usage` fields in `turns.jsonl`, then run a small
`--fork-sample-pct` pass. Apply current provider token prices and Modal runtime
prices to those observed values.

## Reverify final snapshots

If a completed run used a stale or suspicious verifier, restore its final
snapshots and rerun only the current official SWE-bench test command. This does
not make model calls.

Start with a dry run:

```bash
bun run reverify:swebench-results -- \
  --run-dir runs/swebench-first100 \
  --all \
  --dry-run
```

Then run the verifier:

```bash
bun run reverify:swebench-results -- \
  --run-dir runs/swebench-first100 \
  --all \
  --test-timeout-ms 1800000 \
  --sandbox-operation-timeout-ms 1800000 \
  --trajectory-concurrency 4
```

Use `--instance-id` or `--instances-file` instead of `--all` to target tasks.
Existing records with the same official test-command hash—the hash of the
exact generated verifier command—are reused unless `--rerun-reverified` is set.
Results are written under each task’s `result/reverify-official/` directory.
When every worker returns a parsed official outcome, the command also writes a
clean training export containing only rows backed by those reverified results.

Reverification currently requires Modal snapshots. The provider is normally
read from `batch.json`; `--sandbox-provider modal` is only needed when that
metadata is missing.

SWE-bench snapshots default to a seven-day TTL. Expired trajectory snapshots
cannot be reconstructed from the local JSONL/debug files, so new forks or
reverification require collecting those trajectories again. Already exported
contexts, labels, and datasets remain readable. To archive or move a run,
preserve the entire batch directory and its relative `tasks/` layout; copying
only primary JSONL files does not make provider snapshots portable or extend
their lifetime.

## Supported collection flags

The main baseline flags are `--best-model`, `--run-id`, `--instance-id`,
`--instances-file`, `--offset`, `--limit`, `--out-dir`, `--max-turns`,
`--setup-only`, `--rerun-completed`, `--keep-debug-artifacts`, `--no-progress`,
`--verbose`, `--sandbox-provider`, and `--task-concurrency`.

The main fork flags are `--run-dir`, `--models`, `--instance-id`,
`--instances-file`, `--fork-sample-pct`, `--sandbox-concurrency`,
`--rerun-completed`, `--forks-file`, `--prune-debug-artifacts`,
`--sandbox-provider`, `--no-progress`, and `--verbose`. Modal is currently the
only sandbox provider.
