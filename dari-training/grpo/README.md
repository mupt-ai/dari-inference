# GRPO code map

See the [top-level README](../README.md) for how to run. The run path is:

```text
cli/train.ts
  -> config.ts / evals.ts           parse the run config and the raw evals file
  -> run/runState.ts                freeze config, evals, and task groups; resume checks
  -> run/environments.ts            environments -> task rows -> prepared sandbox tasks
  -> run/runLoop.ts + scheduler.ts  stream groups; update per groupsPerUpdate finished
  -> orchestration/groupRunner.ts   one task group: N trajectories and their rewards
```

The GPU policy path is:

```text
HTTP /sample, /update, /health
  -> training/policy_requests.py    request parsing
  -> training/policy_runtime.py     sampling, versions, checkpoints
  -> training/router_grpo.py        constrained {action, turns} decoding, clipped loss
  -> training/training_loop.py      the optimizer step
```

## Runner (`src/`)

- `cli/train.ts` — the entrypoint; `cli/export-evals.ts` starts an evals file from a resolve's public catalog.
- `config.ts` — the run config: agent, lease range, router, evals, environments, GRPO knobs.
- `evals.ts` — the raw evals file, converted 1:1 to the router's eval shape.
- `run/` — frozen run state, environments, and the sequential group loop.
- `orchestration/groupRunner.ts` — one GRPO group from prepared task to policy update.
- `orchestration/turnSelector.ts` — per-turn routing: holds leases, asks the policy when one ends.
- `orchestration/actionPermutation.ts` — anonymous action letters and the policy prompt.
- `orchestration/leaseHistory.ts` — what earlier leases did, shown to the next decision.
- `orchestration/reward.ts` — verifier score minus the scoring-cost penalty, group-standardized.
- `orchestration/groupArtifacts.ts`, `groupPolicyUpdate.ts` — resume artifacts and idempotent updates.
- `orchestration/policyClient.ts`, `policyProtocol.ts` — the policy server HTTP contract.
- `routing/` — the only boundary to production routing (`@dari/routing-backend/routed-runtime`).
- `agent/`, `sandbox/`, `modal/` — the pi agent loop, sandbox tools, and Modal snapshots.
- `adapters/swebench/`, `adapters/harbor/` — task preparation and official grading per environment kind; Harbor reads any `task.toml` task.

## Policy (`training/`)

- `serve_router_grpo.py` — directly attached GPU server; `modal_serve_router_grpo.py` — the same on Modal.
- `serve_router_grpo_tinker.py` — the same protocol backed by Tinker: prefix-tree constrained action sampling, and the clipped loss through `forward_backward_custom`.
- `policy_http.py` — the HTTP transport and bearer check shared by both servers.
- `model_family.py`, `qwen.py`, `meta.py` — tokenizer and thinking protocol per model family.
- `serve_router_grpo_stages.py` — checkpoint comparison dashboard.
- `deploy/` — inference-only deployment of a trained adapter; see [`deploy/README.md`](deploy/README.md).
