# Run artifacts

A collection batch is both a resumable working directory and the source data for
router dataset exports. Do not copy only `decisions.jsonl`: decisions reference
path outcomes and compressed context files elsewhere in the same task result.

## Batch layout

A typical batch looks like this:

```text
runs/swebench-first100/
├── batch.json
├── instances.json
├── status.jsonl
├── summary.json
├── forks.json
├── forks-status.jsonl
├── forks-summary.json
└── tasks/
    └── <task-id>/
        ├── prepared/
        │   └── task-bundle.json
        └── result/
            ├── manifest.json
            ├── status.json
            ├── paths.jsonl
            ├── turns.jsonl
            ├── decisions.jsonl
            ├── contexts/
            └── debug/
```

`batch.json` records the baseline configuration, model, task order, sandbox
settings, timeouts, and bundle references. `instances.json` records the selected
SWE-bench task IDs and dataset order. `status.jsonl` is the append-only baseline
event log, while `summary.json` is its terminal summary. The three `forks-*`
files serve the same roles for fork collection and appear only after that phase
starts.

Each task has its own compact `result/` contract. Dataset builders discover task
results under `tasks/<task-id>/result/`.

## Primary task result contract

### `manifest.json`

The task-level collection configuration and resume identity.

### `paths.jsonl`

One row per completed or attempted trajectory. The baseline path has
`pathId: "baseline"`. Candidate branches include the fork turn, branch model,
final status, final snapshot, turn count, and verifier result. A fork row uses
`rolloutPolicy: "suffix_owner"` because its candidate controls the complete
remaining trajectory.

### `turns.jsonl`

An index of explored turns. Each row records its path and turn number, parent and
resulting snapshots, model, tool-call counts, stop reason, token usage, and a
result-relative `contextPath`.

### `contexts/<path-id>/turn-<nnn>.json.gz`

The self-contained model input for a turn: system prompt, messages, available
tools, snapshots, selected model, usage, and turn metadata. Contexts contain no
candidate outcomes or router labels, which prevents supervision from leaking
into model input.

The context referenced by a router decision is always the baseline context
immediately before that decision.

### `decisions.jsonl`

One router decision per explored baseline handoff point. A decision contains:

- its task, baseline turn, and raw-context reference;
- one candidate model and path reference per model config;
- a `suffix_owner` rollout policy; and
- a derived label with passing, failing, and preferred models.

A typical row looks like this (candidate path IDs point into `paths.jsonl`):

```json
{
  "schemaVersion": 1,
  "kind": "router_decision",
  "decisionId": "pallets__flask-5014--turn-003",
  "taskId": "pallets__flask-5014",
  "pathId": "baseline",
  "turn": 3,
  "contextPath": "contexts/baseline/turn-003.json.gz",
  "rolloutPolicy": "suffix_owner",
  "candidates": [
    {
      "model": {
        "provider": "fireworks",
        "model": "deepseek-v4-flash",
        "thinkingLevel": "high"
      },
      "pathId": "branch-turn-003--fireworks--deepseek-v4-flash--high"
    }
  ],
  "label": {
    "labelStatus": "usable",
    "passingModels": [
      {
        "provider": "fireworks",
        "model": "deepseek-v4-flash",
        "thinkingLevel": "high"
      }
    ],
    "failingModels": [],
    "preferredModel": {
      "provider": "fireworks",
      "model": "deepseek-v4-flash",
      "thinkingLevel": "high"
    },
    "preferenceRule": "first_passing_model_order"
  }
}
```

Turn numbers are one-indexed across commands and artifacts. JSONL files contain
one JSON object per line; optional fields such as snapshots, test results, usage,
and errors are absent when that evidence was not produced.

`labelStatus` has three possible values:

- `usable` means at least one candidate passed. `preferredModel` is the first
  passer in the configured candidate preference order.
- `all_failed` means every candidate has an authoritative failing outcome: a
  completed path with a boolean `test.passed` value from the recognized grader.
- `incomplete` means a candidate is missing, or no candidate passed and at
  least one outcome is unresolved.

`model_error` and `test_error` outcomes are unresolved rather than failures.
They are not included in `failingModels`. If another candidate passed, the row
can still be usable; otherwise the decision remains incomplete.

### `status.json`

The task completion marker written by batch collection. Fork planning requires
a completed baseline marker and a baseline path with a boolean verifier result.

## Joining a decision to its evidence

A decision intentionally stores references rather than duplicating transcripts
and outcomes. To inspect one decision:

1. Read its baseline input from `result/<decision.contextPath>` and decompress
   the JSON.
2. For every entry in `decision.candidates`, find the row with the same
   `pathId` in `result/paths.jsonl`.
3. Compare each path’s `test.passed` value with `decision.label`.

Fork collection performs this join when it derives each decision label. Dataset
exporters then use the stored decision and its referenced context, skipping rows
whose context is missing, corrupt, or not a raw sandbox-turn context.

## Debug evidence

`result/debug/` contains evidence needed for restoration, repair, and auditing:

```text
debug/
├── base-snapshot.json
├── setup-events.jsonl
└── paths/
    └── <path-id>/
        ├── turn-<nnn>/
        │   ├── events.jsonl
        │   └── trace.json
        └── test/
            ├── result.json
            ├── stdout.txt
            └── stderr.txt
```

Setup events are appended while a root image is built, uploaded, and
snapshotted, so long-running environment creation is observable. Turn traces
contain detailed agent execution evidence; verifier directories contain raw
grading output.

Baseline collection keeps debug evidence because fork planning restores
baseline states from it. Fork collection also keeps it by default so a later
candidate pass can reuse the same run. `--prune-debug-artifacts` is therefore a
one-way space-saving step to use only after collection and repair are finished.

Primary files remain provider-independent even though snapshot IDs refer to the
sandbox provider that created them.
