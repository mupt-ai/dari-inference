# GRPO implementation

This is the only supported experiment surface in `llm-router-lab`.

- `src/cli/swebench/run-grpo.ts` is the paid-run entrypoint.
- `src/orchestration/` owns GRPO-specific decisions, rewards, updates, and
  grouped trajectory resume behavior.
- `src/agent/`, `src/modal/`, and `src/sandbox/` are the minimal execution
  closure needed by that entrypoint.
- `src/adapters/swebench/` and `src/cli/swebench/` prepare and grade official
  SWE-bench tasks.
- `training/` owns the GPU policy server and checkpoint-stage dashboard.

Run commands from the `llm-router-lab` root. See the root
[`README.md`](../README.md) for deployment, training, evaluation, and stage
serving instructions.
