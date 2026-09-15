# dari-training

This checkout is focused on the online GRPO router experiment. The active
implementation lives in [`grpo/`](grpo/).

The current checkpoint recommendation is **v10**. Stage serving does not
hard-code that choice: set `"defaultStageId": "v10"` in the stage manifest so
the dashboard opens on v10 while still allowing comparisons with every saved
phase.

## What the GRPO run does

The run trains a router policy directly against verified SWE-bench outcomes:

```text
production router config + public eval catalog
  -> seeded eval and action permutations
  -> GRPO policy chooses a model/reasoning slot for each agent turn
  -> Modal runs grouped SWE-bench trajectories
  -> official verifier produces pass/fail outcomes
  -> group-relative reward updates the policy
  -> one durable checkpoint per successful policy update
```

The policy starts from `Qwen/Qwen3.6-35B-A3B` with a new LoRA adapter. It does
not warm-start from the old SFT output. A new training run requires policy
health to report `base_model`, policy version `0`, and zero applied updates;
continuing a durable GRPO checkpoint requires the explicit
`--continue-grpo-checkpoint` flag.

Production routing behavior remains owned by `../dari-routing-backend`. Dari
Training loads that package's routing-state export so candidates, reasoning
levels, prices, pruning, selector prompts, and the enabled public eval catalog
match production. Production code must not import from this project.

## Layout

- `grpo/src/orchestration/` — action/eval permutations, policy HTTP client,
  grouped rollout execution, rewards, and per-turn routing.
- `grpo/src/cli/swebench/` — the supported SWE-bench GRPO entrypoint and task
  preparation path.
- `grpo/src/agent/`, `modal/`, and `sandbox/` — the trajectory runtime and
  Modal snapshot lifecycle used by GRPO.
- `grpo/src/routing/` — the narrow production-routing boundary.
- `grpo/training/` — the GRPO objective, base policy, live policy server, Modal
  deployment, tests, and multi-stage dashboard/server.
- [`grpo/deploy/`](grpo/deploy/README.md) — configurable private Hugging Face
  upload and inference-only OpenAI-compatible Modal deployment.
- [`grpo/README.md`](grpo/README.md) — the active run and GPU-policy happy paths,
  with ownership for each module.
Generated runs, selected rows, traces, checkpoints, and stage manifests remain
untracked. Keep large artifacts outside the checkout or under ignored `runs/`
paths.

## Install and validate

You need Bun 1.3.13 or newer and Node.js 22.19 or newer.

```bash
bun install --frozen-lockfile
bun run typecheck
bun run test:coverage
bun run build
```

The Python policy code requires PyTorch, Transformers, PEFT, and bitsandbytes.
The Modal image in `grpo/training/modal_serve_router_grpo.py` pins the deployed
environment.

## Start the policy server

The Modal deployment uses one H100, a persistent checkpoint volume, a shared
Hugging Face cache, and the `GRPO_POLICY_TOKEN` secret:

```bash
modal deploy grpo/training/modal_serve_router_grpo.py
```

The deployment resumes the newest durable `checkpoint-*` in its configured
volume. For a genuinely new run, use a fresh app/checkpoint volume and verify
`POST /health` reports the clean base-model state before spending on tasks.

For a directly attached GPU instead of Modal, run the same policy service from
the training directory:

```bash
cd grpo/training
python serve_router_grpo.py \
  --out /path/to/checkpoints \
  --host 0.0.0.0 \
  --port 8765
```

## Run SWE-bench GRPO

The runner needs Modal credentials, credentials for the production candidate
models, a Dari router identity, and the same bearer token as the policy server.
Training accepts 8–40 tasks; fixed-policy evaluation accepts 1–12. Defaults are
10 tasks, 6 trajectories per group, seed 42, and a $200 provider-cost budget.
The policy prompt shows each action's raw leaderboard value on that
benchmark's own scale, with the scale bounds and the benchmark description
(which names the metric: accuracy, Elo, index, …) in the benchmarks glossary.
Pass `--eval-score-format standing` to show each action's rank and z-score on
the scored candidate group instead, which is what production prompts with
today. The format is frozen in the run manifest; runs started before it existed
resume only with `standing`.

```bash
export DARI_ROUTER_API_KEY="..."
export GRPO_POLICY_TOKEN="..."
export MODAL_TOKEN_ID="..."
export MODAL_TOKEN_SECRET="..."
export FIREWORKS_API_KEY="..."

bun run grpo:run-swebench -- \
  --router-id "<production-router-id>" \
  --policy-endpoint "https://<policy-host>" \
  --tasks 10 \
  --trajectories 6 \
  --budget-usd 200 \
  --seed 42 \
  --out-dir runs/grpo-first
```

By default, each task group's permutation seed is `--seed` plus its zero-based
index. Use `--group-seeds` with exactly one comma-separated seed per task to pin
non-sequential groups; the resolved seeds are frozen in the run manifest.

Use `--budget-usd 500` for the larger authorized burn. Re-running the exact
command with the same output directory resumes frozen tasks, eval permutations,
completed trajectories, policy decisions, and the policy-version chain. Do not
change run-defining flags while resuming.

To evaluate a fixed checkpoint without updating it:

```bash
bun run grpo:run-swebench -- \
  --evaluation \
  --router-id "<production-router-id>" \
  --policy-endpoint "https://<policy-host>" \
  --tasks 10 \
  --trajectories 1 \
  --budget-usd 100 \
  --out-dir runs/grpo-v10-eval
```

## Compare saved stages and route arbitrary prompts

`serve_router_grpo_stages.py` loads every adapter listed in a stage manifest
onto one CUDA GPU. Its dashboard shows stored results, switches between phase
models, runs saved probes, and accepts arbitrary coding requests through
`POST /api/route`.

```bash
cd grpo/training
python serve_router_grpo_stages.py \
  --manifest /path/to/stages.json \
  --host 0.0.0.0 \
  --port 8767
```

Set `defaultStageId` to `v10` in that manifest for the current preferred model.
The manifest should reference copied, durable checkpoint directories rather
than live training temp paths.
