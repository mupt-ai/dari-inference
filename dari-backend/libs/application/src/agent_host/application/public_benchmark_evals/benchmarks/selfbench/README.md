# SelfBench

[SelfBench](https://selfbench.dev) turns a repository's merged pull requests
into coding-agent tasks with hidden tests, runs model settings on them, and
publishes each repository's accuracy and cost per task.

Dari syncs one public eval per released repository, listed in
`SELFBENCH_REPOSITORIES` in `../descriptions.py`. To add a repository after it
is released on selfbench.dev, add its eval ID, full name, and a short summary
there and run the targeted tests and a sync.

## Fetching

Each eval reads SelfBench's Public Results API:

```text
GET https://selfbench.dev/api/public/results/{owner}/{name}
```

The response lists one current release per publisher. Only the release
published by `SELFBENCH_PUBLISHER` (`mupt-ai`, Dari's own organization) is
read, so third-party releases of the same repository never reach Dari's
curated evals. The human-facing `source_url` is the repository page on
selfbench.dev.

## Extraction

- Each release lists `settings`; a setting's `id` is
  `catalogId|harness|reasoningLevel`, for example `gpt-6-luna|codex|high`.
- Score field: `accuracy`, the percentage of tasks whose hidden tests pass
  (0–100). Higher is better.
- Cost field: `costPerTaskUsd`, model API USD per task, stored as a published
  (not estimated) cost.
- Date: the release's `releasedAt`.

## Model mappings

Aliases map a Dari model slug at one reasoning level to an exact setting `id`,
which fixes the harness. `source_wide` holds the default harness per model:
Claude Code for Anthropic models, Codex for OpenAI models, and Pi for
open-weight models. Releases that ran an open-weight model only under Codex
override it in `eval_scoped`.

The October 15, 2026 review confirmed Haiku 5.5 Claude Code runs at `high`
and `low` on `earendil-works/pi`, `getsentry/sentry`, `PostHog/posthog`, and
`vercel/next.js`. Exact setting IDs preserve both efforts and their published
costs. Other repositories emit no Haiku score until their releases include it.
The October 19, 2026 public results API lists the exact setting
`deepseek/deepseek-v4.1-flash-1017|pi|high` with catalog ID
`deepseek/deepseek-v4.1-flash-1017` and label "DeepSeek V4.1 Flash 1017";
it maps to the 1017 catalog model at `high`, separately from the undated model.

## Intentionally unmapped rows

- `claude-sonnet-5-5|*`: Claude Sonnet 5.5 is not in the built-in router
  catalog.
- Codex rows for open-weight models where the same release also has a Pi row:
  one harness per model and reasoning level.
