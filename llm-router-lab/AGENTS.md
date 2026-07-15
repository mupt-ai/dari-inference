# LLM Router Lab Instructions

This is the private research and evaluation project for collecting router outcomes, building datasets, and training routing policies.

## Boundaries

- Production routing behavior is owned by `../dari-routing-backend`.
- Experiments may depend on production routing code when exact behavior matters. Reuse the production implementation through an explicit boundary rather than copying pruning, pricing, cache, prompt, or compatibility logic into the lab.
- The dependency is one-way: production services must never import lab code.
- Keep this project’s Bun and Python environments independent from sibling projects.

## Artifacts And Secrets

- Never commit `runs/`, `data/`, checkpoints, generated traces, credentials, or `.env` files.
- Large artifacts may live outside this checkout; commands should accept explicit input/output paths rather than assuming artifacts are committed beside the source.
- Provider and sandbox calls cost money. Unit tests and ordinary validation must not make live external calls.

## Validation

Run from `llm-router-lab/`:

```bash
bun install --frozen-lockfile
bun run typecheck
bun run test:coverage
bun run build
```

For Python training changes, also run the focused Python tests and compilation checks documented by the experiment.
