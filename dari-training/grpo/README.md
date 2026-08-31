# GRPO implementation

This is the only supported experiment surface in `dari-training`.

The current code intentionally does not load pre-cleanup run or routing-decision
artifacts. Trained LoRA adapters and `training_state.pt` checkpoints keep their
existing format and remain loadable.

## Happy paths

A paid run is intentionally layered:

```text
run-grpo.ts
  -> loadOrCreateRunState()
  -> runTaskGroups()
  -> runGrpoTaskGroup()
  -> runTrajectories()
  -> trajectoryOutcomes()
  -> updateGroupPolicy()
```

The GPU policy has a separate, equally small path:

```text
HTTP or Modal request
  -> policy_requests.py validates the boundary
  -> GrpoPolicyRuntime.sample() or .update()
  -> training_loop.py applies the optimizer step
  -> router_grpo.py constrains actions and computes the clipped loss
  -> policy_runtime.py saves the updated LoRA checkpoint
```

## Code map

### Run orchestration

- `src/cli/swebench/run-grpo.ts` — thin executable entrypoint and top-level failure handling.
- `src/cli/swebench/run-options.ts` — CLI flags and validated run options.
- `src/cli/swebench/run-state.ts` — frozen task/eval state and policy-version continuity.
- `src/cli/swebench/run-task-groups.ts` — the sequential task loop, budget guard, and summaries.

### One GRPO group

- `src/orchestration/groupRunner.ts` — the linear group happy path.
- `src/orchestration/groupArtifacts.ts` — manifests, trajectory resume state, and recorded decisions.
- `src/orchestration/groupPolicyUpdate.ts` — rewards-to-decisions conversion and idempotent policy updates.
- `src/orchestration/actionPermutation.ts` — anonymous action mapping and policy-prompt construction.
- `src/orchestration/turnSelector.ts` — one policy sample mapped to one real model/reasoning pair.
- `src/orchestration/reward.ts` — verifier/cost rewards and group-relative advantages.
- `src/orchestration/policyClient.ts` — policy-server HTTP transport and update retry behavior.
- `src/orchestration/policyProtocol.ts` — typed policy request/response contracts.

The optional GRPO agent-step penalty uses `max(0, SandboxTrajectoryRecord.modelCalls - 1)`
as its normalization basis. `modelCalls` includes retry attempts and is closest
to paid executor/provider calls; each trajectory reward also records raw
`turnCount` and `modelCallCount` for diagnosis.

### GPU policy

- `deploy/` — configurable private HF artifact upload and inference-only,
  OpenAI-compatible Modal serving; see [`deploy/README.md`](deploy/README.md).
- `training/router_model.py` — quantized Qwen loading and LoRA attachment.
- `training/router_grpo.py` — constrained generation, action log-probabilities, and clipped GRPO loss.
- `training/training_loop.py` — the isolated optimizer step: recompute probabilities, accumulate gradients, clip, and step.
- `training/policy_requests.py` — typed HTTP request parsing.
- `training/policy_runtime.py` — sampling, policy versions, and checkpoints.
- `training/serve_router_grpo.py` — directly attached GPU HTTP server.
- `training/modal_serve_router_grpo.py` — Modal H100 deployment.
- `training/serve_router_grpo_stages.py` — saved-checkpoint comparison server and dashboard.

`src/agent/`, `src/modal/`, and `src/sandbox/` are the execution substrate used to run and verify trajectories. `src/adapters/swebench/` owns SWE-bench task preparation and official grading. Production routing behavior remains behind `src/routing/productionRouting.ts`.

Run commands from the `dari-training` root. See the root [`README.md`](../README.md) for deployment, training, evaluation, and stage-serving commands.
