# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

This repo is the Dari monorepo root. Four top-level subprojects live side by
side here; each is its own build with its own tooling:

- `agent-host/` — Python control plane (`services/api`), Temporal session
  worker (`services/worker`), TypeScript pi-kernel worker
  (`services/pi-worker`), shared `libs/*`, and `terraform/`. **Has its own
  `CLAUDE.md` and `AGENTS.md`** — read them before touching anything under
  `agent-host/`. Do not duplicate that guidance here.
- `dari-cli/` — public Go CLI (`module github.com/mupt-ai/dari-cli`). Mirrored
  to `mupt-ai/dari-cli` on every push to `main` via
  `.github/workflows/mirror-public.yml`. Treat this directory as public code.
- `dari-dev-examples/` — minimal runnable agent bundles (`hello-pi/`, etc.).
  Mirrored to `mupt-ai/dari-dev-examples` the same way. Also public.
- `dari-skill/` — public skill for AI coding tools (Claude Code, Codex)
  that walks users through deploying a Dari agent. Mirrored to
  `mupt-ai/dari-skill` the same way. Also public.
- `docs/` — Mintlify site published at `https://docs.dari.dev`. Entry points
  are `docs/docs.json` (navigation) and `docs/manifest.mdx` (canonical
  `dari.yml` schema).

The public `dari` CLI is the one in `dari-cli/` here; per `agent-host/AGENTS.md`,
do **not** make the Python services or their tests depend on a sibling CLI
checkout. The two subprojects share a repo but not a build.

## Public-mirror caveat

`dari-cli/`, `dari-dev-examples/`, and `dari-skill/` are force-pushed
(`git subtree split` → `refs/heads/main`) to public GitHub repos every time
`main` advances. Anything committed under those prefixes becomes public
immediately — no secrets, no internal-only docs, no references to
`agent-host/` internals. History is rewritten on each push, so external
forks/PRs against those mirrors won't survive.

## Common commands

Most work happens inside one subproject. `cd` into it first.

```bash
# Python services (see agent-host/CLAUDE.md for the full command list)
(cd agent-host && uv sync --group dev --frozen && uv run pytest tests)
(cd agent-host && bash scripts/run_predeploy_checks.sh)

# Go CLI — matches what PR Checks runs
(cd dari-cli && go vet ./... && go test -race ./... && go build ./...)

# Docs (Mintlify)
(cd docs && npm install && npx mint dev)
```

## Pre-commit

The root `.pre-commit-config.yaml` has one hook: for any changed file under
`agent-host/`, it `cd`s into `agent-host/` and delegates to that subproject's
own `pre-commit` config. Running `pre-commit install` once at the repo root is
enough — **do not** additionally install hooks inside `agent-host/`, and do
not add sibling hooks here for `dari-cli/` or `dari-dev-examples/` unless
explicitly requested. The dari-cli subproject runs its own checks through the
`dari-cli` job in `.github/workflows/pr-checks.yml`.

## CI layout (at this root, not under `agent-host/`)

`.github/workflows/` at the monorepo root runs the whole-repo gates:

- `pr-checks.yml` — runs `agent-host/scripts/run_predeploy_checks.sh` (Python
  predeploy gate, with a real Postgres service), the Go `dari-cli` job
  (`go vet` / `go test -race` / `go build`), and — only when
  `agent-host/terraform/**` or `.github/workflows/**` changed — Terraform
  fmt + plan for both `dev` and `prod`.
- `deploy-dev.yml` / `deploy-prod.yml` / `deploy-reusable.yml` — environment
  deploys. Paths inside these workflows are prefixed with `agent-host/`
  because the Python stack isn't at repo root anymore; when editing anything
  related to deploy, keep the `agent-host/...` prefix intact.
- `mirror-public.yml` — the subtree-split mirror described above.
- `bootstrap.yml` — one-time GCP bootstrap helper.

When adding or moving Python paths referenced from CI, grep under
`.github/workflows/` for the old path and update every hit — the workflows
here assume the `agent-host/` prefix, which is easy to miss when copy-pasting
commands from `agent-host/CLAUDE.md` (which assumes its own cwd).
