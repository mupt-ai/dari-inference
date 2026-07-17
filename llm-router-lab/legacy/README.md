# Legacy router-lab experiments

This directory archives the pre-GRPO research surface: baseline/fork data
collection, snapshot commands, auditing and reverification, dataset builders,
SFT/policy/DPO training scripts, and their original documentation.

Legacy code is intentionally excluded from the package scripts, TypeScript
configuration, coverage gate, and supported dependency closure. It is kept for
reference and is not guaranteed to run after the active shared runtime moved to
`../grpo/`. If an experiment needs to be revived, restore it in a separate
branch and give it an explicit package/config boundary instead of importing it
back into the GRPO build.

- `src/` — archived TypeScript collection, dataset, and command code.
- `training/` — archived SFT, policy, and DPO Python experiments.
- `docs/` — documentation for the archived workflows.
