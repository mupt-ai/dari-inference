# llm-router-lab

`llm-router-lab` collects training data for an LLM router that decides which
model should take over a coding-agent trajectory at an LLM-call boundary.

The collector first lets a designated baseline model attempt a task from start
to finish. It snapshots the sandbox before every agent turn, then restores those
snapshots and gives each candidate model the rest of the task. The verifier
outcomes show which candidate is preferred under a user-defined ordering and
still succeeds at each handoff point. Those decisions can then be exported as
router training data.

```text
benchmark tasks
    -> designated-model baselines
    -> candidate-model forks from baseline snapshots
    -> verifier outcomes and router labels
    -> SFT or preference-training datasets
```

SWE-bench Verified and Modal are the built-in path, but the collection format is
task-agnostic. This project contains collection, auditing, dataset-export, and
reference training tools; it does not contain a production router runtime.

## Monorepo boundary

This project lives beside `../dari-routing-backend`, which owns production
routing behavior. New online routing experiments use
`src/routing/productionRouting.ts` and the explicit `@dari/routing-backend`
package export for compatibility, pruning, pricing, cache state, and selector
serialization. Agent Host supplies the complete enabled public eval catalog;
`src/grpo/evalPermutation.ts` snapshots it and samples seeded 5–10-card group
permutations with descriptions and score provenance. Training does not depend
on one router's imported-eval list, and the lab keeps no independent checked-in
eval snapshot. Production services must not import from the lab; the projects
retain separate package environments and lockfiles.

Generated runs, datasets, traces, and checkpoints are ignored and may live
outside this checkout. Commands accept explicit input and output paths so large
artifacts do not need to move with the source project.

## Quick start

You need [Bun](https://bun.sh/) 1.3.13 or newer, Node.js 22.19 or newer, a
[Modal](https://modal.com/) account, and an API key for at least one supported
model provider. Collection uses paid sandbox and model inference.

Install the dependencies and check the checkout:

```bash
bun install
bun run typecheck
bun run test:coverage
```

Authenticate with Modal, then set the key for the provider used below. You can
also authenticate Modal with `pip install modal && modal setup` instead of
exporting token variables.

```bash
export MODAL_TOKEN_ID="..."
export MODAL_TOKEN_SECRET="..."
export FIREWORKS_API_KEY="..."
```

Run one SWE-bench baseline. This fetches the task, starts its official
SWE-bench image on Modal, lets the baseline model work for up to 10 turns, and
runs the official verifier.

```bash
RUN_DIR=runs/quickstart

bun run collect:swebench-baselines -- \
  --instance-id pallets__flask-5014 \
  --best-model fireworks/deepseek-v4-pro:high \
  --max-turns 10 \
  --out-dir "$RUN_DIR"
```

Audit the completed baseline before spending money on forks:

```bash
bun run audit:swebench-run -- \
  --run-dir "$RUN_DIR" \
  --require-clean
```

Now restore each baseline pre-turn snapshot and let the candidate models own the
remaining suffix. List models in your preferred passing order—typically from
cheapest/weakest to most expensive/strongest. That order defines the label.

```bash
bun run collect:swebench-forks -- \
  --run-dir "$RUN_DIR" \
  --models fireworks/deepseek-v4-flash:high,fireworks/deepseek-v4-pro:high \
  --sandbox-concurrency 2
```

The resulting router decisions are in:

```text
runs/quickstart/tasks/pallets__flask-5014/result/decisions.jsonl
```

This one-task run is useful for understanding the workflow, but it is too small
for a meaningful train/validation split. For a real collection, select more
tasks with `--limit`, `--instance-id`, or `--instances-file`, then follow the
dataset and training guide.

## How collection works

A **baseline** is one complete, graded trajectory from the designated best
model. It may pass or fail; either way, its snapshots define the states to
explore. A **fork** starts from the snapshot immediately before a baseline turn
and lets one candidate model handle every remaining turn. The research target
is therefore a model-ownership handoff, not a router that switches models again
on the following turn. Keeping the same model for the suffix preserves its
conversation prefix and allows provider prompt-cache reuse across later calls.

The candidate list is an explicit preference policy, not an objective strength
ranking discovered by the tool. Put configs in the order you want passing
models preferred—usually estimated cost first, with latency or reliability used
to break ties—and record that policy with the experiment.

For a baseline with `T` turns and `M` candidates, the collector runs at most
`T × M` candidate suffixes. It does not explore the full `M^T` model-switching
tree. See the [glossary](docs/glossary.md) for the terminology used throughout
the artifacts and dataset tools.

## Documentation

- [Collecting SWE-bench trajectories](docs/collection.md) covers model
  providers, baseline and fork options, resuming, auditing, and reverification.
- [Task bundles](docs/task-bundles.md) explains the generic task contract and
  how to collect non-SWE-bench tasks.
- [Run artifacts](docs/run-artifacts.md) documents the output directories,
  router labels, raw contexts, and debug evidence.
- [Datasets and training](docs/datasets-and-training.md) covers eval metadata,
  SFT export, reference training/evaluation, and the advanced policy/DPO path.
- [Snapshot runner](docs/snapshot-runner.md) documents the lower-level
  persistent-sandbox command for plain shell steps.
- [Glossary](docs/glossary.md) defines the project’s core terms.

## Development checks

```bash
bun run typecheck
bun run test:coverage
bun run build
```
