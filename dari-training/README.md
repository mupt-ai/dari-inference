# dari-training

GRPO training for the Dari router policy. A coding agent solves real tasks in
Modal sandboxes. At every routing decision the policy picks a model and a lease
(how many turns to keep that model), and the verified outcome of each
trajectory becomes the reward.

```text
config.json ─ environments ─> tasks ─> N trajectories per task (Modal)
            ─ evals ────────> raw benchmark evidence in every policy prompt
            ─ agent, lease ─> pi agent; every decision = {action, turns ≥ 5}
            ─ router ───────> candidates, prices, pruning (production routing)
policy server (GPU or Tinker) <─ /sample per decision, /update per task group
```

The reward is the verifier's score (`1 if tests pass else 0` for pass/fail
verifiers) times `1 − 0.25 × cost / (cost of the priciest scoring rollout)`:
for pass/fail tasks, `passed − 0.25 × cost / max passing cost`, with failures
unpriced. Advantages are each rollout's reward minus its task group's mean, without dividing by the spread.

## One run = one config file

Copy [`grpo/configs/example.json`](grpo/configs/example.json). Relative paths
resolve against the config file.

```jsonc
{
  "agent": "pi",                        // the coding agent (pi is the only one today)
  "sandbox": "modal",                   // or "e2b" (needs E2B_API_KEY)
  "maxTurns": 200,                      // agent turns per trajectory
  "lease": { "minTurns": 5, "maxTurns": 200, "decisionLag": 2 },
  "router": { "frozenResolve": "resolves/set-a.json" },   // or { "routerId", "organizationId" }
  "evals": { "path": "../evals/coding.json", "imputation": true, "noise": 0.01 },
  "environments": [
    { "kind": "swebench", "instances": ["django__django-11099"] },
    { "kind": "harbor", "dataset": "dari-ai/nextjs-selfbench", "tasks": ["<task-id>"] },
    { "kind": "harbor", "dataset": "FineEnvs/MiMo-V2.6-RL-harbor-terminal", "count": 16 },
    { "kind": "harbor", "path": "../environments/my-tasks" }
  ],
  "trajectories": 6,                    // rollouts per task group (≥ 2 to train)
  "groupsPerUpdate": 4,                 // finished task groups per policy update
  "concurrentGroups": 8,                // task groups rolling out at once
  "maxPolicyLag": 1,                    // drop decisions this many versions stale
  "epochs": 1,                          // passes over the task list
  "seed": 42,
  "budgetUsd": 200,                     // provider spend guard
  "policy": { "endpoint": "http://127.0.0.1:8765", "tokenEnv": "GRPO_POLICY_TOKEN" }
}
```

### Environments

Each environment expands to a list of tasks. Environments are interleaved
round-robin in config order, and every task runs once per epoch.

- `swebench`: SWE-bench Verified instance ids. Graded by the official harness.
- `harbor` + `dataset`: [Harbor](https://harborframework.com) tasks from a
  Hugging Face dataset (every directory holding a `task.toml`), pinned to the
  revision the run started at.
- `harbor` + `path`: a local directory of Harbor task directories, copied into
  the run when it starts.

A Harbor environment runs the named `tasks`, `count` of them drawn with the run
seed, or all of them. Tasks run the way Harbor runs them: the agent gets
`instruction.md` in the `[environment]` image (`docker_image`, or
`environment/Dockerfile`) at its `workdir`, after the healthcheck command as
one-time setup. The verifier runs `[[verifier.collect]]`, then `tests/test.sh`
as `verifier.user` with `[verifier.env]` (`${VAR:-default}` filled from the
launching shell), in the agent's environment or, with `environment_mode =
"separate"`, in one built from `tests/` that receives the task's `artifacts`.
The score is `/logs/verifier/reward.txt` or `reward.json`'s `reward`, in
[0, 1]; a verifier that writes neither leaves the rollout unscored. A task's
`solution/` never enters the run.

The agent (pi) acts as `[agent].user`, and each `[[environment.mcp_servers]]`
(streamable HTTP) adds its tools to pi's. Its last message is written to
`/logs/agent/pi.txt` as Harbor's OpenCode text event, for graders that judge
the answer itself.

Every turn and the verifier start from filesystem snapshots, which keep files
but not processes. A task whose setup starts services needs `startCommand` to
start them again in each restored sandbox. MiMo general's MCP backends:

```jsonc
{ "kind": "harbor", "dataset": "FineEnvs/MiMo-V2.6-RL-harbor-general", "count": 16,
  "startCommand": "timeout 300 python3 /installed-agent/sidecar_entrypoint.py --start-and-detach" }
```

### Evals

The policy sees raw scores on each eval's own scale, never normalized, and
every eval appears in every decision with its description. Two knobs match the
previous runs:

- `imputation` (default on): a candidate scored on an eval only at another
  reasoning effort gets production's imputed score for its own effort, using
  effort ratios learned from the router resolve's public eval catalog. The
  resolve must carry that catalog.
- `noise` (default 0.01): each group shifts every score by seeded Gaussian
  noise with a standard deviation of that fraction of the eval's range,
  clamped to ±2.5σ and to the bounds. The noisy evals are frozen per group in
  `groups.json`. Use 0 to show exact values.

```json
[
  {
    "name": "SWE-bench Verified",
    "description": "Percent of real GitHub issues an agent resolves; higher is better.",
    "min": 0,
    "max": 100,
    "scores": {
      "anthropic/claude-sonnet-4-6": 72.4,
      "openai/gpt-5:high": 70.1
    }
  }
]
```

Score keys are `<provider>/<model>`, which covers every reasoning effort, or
`<provider>/<model>:<effort>`, which covers only that effort. A candidate with
no score (and no imputed one) on an eval is shown without one, and the prompt
says so. To start
from the public catalog in a frozen resolve:

```bash
bun run export-evals -- --resolve resolve.json --out grpo/evals/coding.json \
  --ids evl_public_vals_swe_bench_verified,evl_public_aa_terminalbench_hard
```

### Agent and leases

Every routing decision is a lease `{"action": "B", "turns": N}`, and the policy
may pick any whole `N` from `lease.minTurns` (at least 5) to `lease.maxTurns`.
The lease ends early only if production prunes its model; the next decision
then comes immediately. Training never falls back or serves speculatively:
every turn runs on exactly the model the policy chose, and a model that fails
fails the turn (after its retries) rather than silently handing the work, and
the credit, to another model. `decisionLag` matches production's prefetch: the next
decision is made from the state 2 turns before the lease ends.

### Throughput: streaming groups and async updates

Up to `concurrentGroups` task groups roll out
at once, and a new one starts as soon as a slot frees up, so one slow task
never holds the rest back. Every `groupsPerUpdate` finished groups (default 4)
become one policy update, which trains while rollouts continue on the current
weights. Updates take the earliest-started finished groups first, so groups
sampled from the oldest policy are used before they fall too far behind. Advantages stay centered on each task's own group mean, and each
trajectory carries equal weight in its update.

A trajectory can therefore span an update: each decision records the policy
version that sampled it and its log-probabilities, and the clipped importance
ratio corrects for the difference. Decisions more than `maxPolicyLag` versions
(default 1) behind the policy being updated are dropped, and the scheduler
never starts a group whose update would land more than `maxPolicyLag` updates
ahead, so at most `(maxPolicyLag + 1) × groupsPerUpdate` groups are ever in
flight (the default `concurrentGroups`). For more parallelism raise
`groupsPerUpdate` (bigger, less frequent updates) or `maxPolicyLag` (more
off-policy); `maxPolicyLag: 0` is fully on-policy.

The budget guard stops starting groups once another could overrun
`budgetUsd` (pricing each in-flight group at the priciest so far); groups that
already finished still make their update.

Overlap needs a policy server that samples while it trains. The Tinker server
does; the directly attached GPU server serializes the two on its GPUs, so
there rollouts that need a decision wait out each update.

### Sandboxes: Modal or E2B

`"sandbox": "modal"` (default) runs agents in Modal sandboxes. `"sandbox":
"e2b"` runs them on E2B with `E2B_API_KEY`: each task's official SWE-bench
image, or each Harbor environment's Dockerfile or registry image, becomes an
E2B template on first use (reused by name; a Harbor template fixes the task's
`cpus` and `memory_mb`), every turn is an E2B snapshot that trajectories fork
from, and a group's snapshots are deleted once its result is durable. Harbor
tasks with MCP servers still need `"modal"`. A separate verifier's
`tests/docker-compose.yaml` sidecars (Postgres, Redis, and the like) need
`"e2b"`: its template installs Docker and pre-pulls their images, and before
the tests they run the way Harbor's DinD environments run them, on the host
network with every service name resolving to `127.0.0.1`. E2B limits concurrent sandboxes per team
(Hobby 20, Pro 100 by default), so size `concurrentGroups × trajectories` to the
plan. A sandbox's timeout is an hour from its last command (every command
extends it), so an abandoned sandbox stops billing within the hour on any
plan.

## Run on a GPU

Start the policy server on the GPU box. A bf16 Qwen3.6-35B-A3B needs two H100s.

```bash
cd dari-training/grpo/training
uv venv && uv pip install -r requirements.txt
uv run python serve_router_grpo.py --out ~/grpo/checkpoints/my-run --port 8765
```

`POST /health` must report `initialization: base_model`, policy version 0, and
no applied updates before a new run starts. Pass `--resume-from-checkpoint
<dir>` together with the runner's `--continue-checkpoint` to keep training a
checkpoint. Each update writes `checkpoint-NNNN/` under `--out`.

Then run the runner from any machine with Bun, Modal credentials, and the
candidate models' provider keys. If that machine isn't the GPU box, tunnel to
the server first: `ssh -N -L 8765:127.0.0.1:8765 gpu-box`.

```bash
cd dari-training
bun install --frozen-lockfile
export MODAL_TOKEN_ID=... MODAL_TOKEN_SECRET=...
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=... FIREWORKS_API_KEY=...   # whatever the router uses
export OPENAI_CODEX_AUTH_FILE=~/.codex/auth.json   # when OpenAI models are served through Codex
export GRPO_POLICY_TOKEN=...   # only if the policy server was started with one

bun run train -- --config grpo/configs/my-run.json --out-dir runs/my-run
```

To resume after any crash, re-run the same command with the same `--out-dir`.
Finished groups, applied updates (including one the server applied just
before a crash), finished trajectories, recorded decisions, and the policy
version chain all resume. A changed config, evals file, or router resolve is
refused; raising `budgetUsd` or moving the policy endpoint is allowed.

To evaluate a fixed checkpoint without updating it (one trajectory per task is
fine), run:

```bash
bun run train -- --config grpo/configs/holdout.json --out-dir runs/holdout-v25 --evaluation
```

`runs/<run>/summary.json` holds the pass rate, spend, and one result per update
and group. `status.jsonl` is the event log, `tasks/<task>/grpo/` has every
trajectory and routing decision, and `updates/update-NNNN/` has each policy
update's plan and result.

The Modal deployment of the same server is
`modal deploy grpo/training/modal_serve_router_grpo.py`: two H100s, a persistent
checkpoint volume, and `GRPO_POLICY_TOKEN` from a Modal secret.

## Run on Tinker

To train without managing a GPU, run the policy on
[Tinker](https://tinker-docs.thinkingmachines.ai/). The Tinker server speaks
the same HTTP protocol, so the run config only needs `policy.endpoint` pointed
at it. It needs `tinker>=0.30.4` (the first SDK we verified with
`target_prompt_logprobs`), `torch`, and `transformers` (no CUDA, PEFT, or
bitsandbytes) and a `TINKER_API_KEY`:

```bash
export TINKER_API_KEY=...
export GRPO_POLICY_TOKEN=...   # optional; when set, every request must carry it

cd dari-training/grpo/training
uv run --with 'tinker>=0.30.4' --with torch --with transformers \
  python serve_router_grpo_tinker.py \
  --out ~/grpo/tinker-state/my-run \
  --model Qwen/Qwen3.6-35B-A3B \
  --max-thinking-tokens 256 \
  --port 8765
```

Then run `bun run train` exactly as above. Every update saves a Tinker
`save_state` checkpoint and records its `tinker://` path in
`<out>/tinker_policy_state.json`; restart the server with `--resume` (and the
runner with `--continue-checkpoint` for a new run) to continue from it. Only
temperature 1.0 is supported. Defaults match the GPU server: LoRA rank 32
(`--lora-r`), AdamW at `--lr 1e-5`, clip epsilon 0.2. An update (all
decisions from `groupsPerUpdate` task groups) is sent as several
`forward_backward` calls of at most `--update-chunk-tokens` tokens that
accumulate into one optimizer step. All chunks are in flight at once, with
the optimizer step queued behind them, so Tinker's workers stay busy for the
whole update. Sampling keeps serving the current weights while an update
trains, which is what lets rollouts overlap updates.

## Compare saved checkpoints

`serve_router_grpo_stages.py` loads every adapter in a stage manifest onto one
GPU and serves a dashboard for comparing them and routing arbitrary prompts:

```bash
cd grpo/training
python serve_router_grpo_stages.py --manifest /path/to/stages.json --port 8767
```

Deploying a trained adapter for production inference lives in
[`grpo/deploy/`](grpo/deploy/README.md). Production currently offers the policy
the fixed lease menu `SELECTOR_LEASE_TURNS`, so serving a policy trained on
free-form leases also needs that menu widened.

## Validate

```bash
bun install --frozen-lockfile && bun run typecheck && bun run test:coverage && bun run build
cd grpo/training && uv run --no-project --with pytest --with torch \
  --with transformers==5.13.0 --with peft==0.18.1 python -m pytest -q
```

Tests never make paid provider or sandbox calls. Runs, resolves, and
checkpoints stay untracked under `runs/`.
