# dari-dev-examples

Runnable example bundles for [Dari](https://dari.dev) — a control plane for
durable agent APIs. Each example is a minimal, self-contained project you can
validate, dry-run, and publish with the `dari` CLI.

Full docs: https://docs.dari.dev

## Setup

### 1. Install the CLI

```bash
uv tool install dari-cli
```

Or before a PyPI release:

```bash
uv tool install git+https://github.com/mupt-ai/dari-cli.git
```

### 2. Log in

```bash
dari auth login
```

This opens a browser, bootstraps a personal org on first login, and caches an
org API key locally.

### 3. Store runtime credentials

Examples declare required secret names in `dari.yml` under `secrets:`. Upload
values for the current org with:

```bash
dari credentials add ANTHROPIC_API_KEY
dari credentials add OPENAI_API_KEY
dari credentials list
```

### 4. Create an execution backend (Pi only)

Pi deploys require an execution backend. Create one once per org:

```bash
dari execution-backends create --name "Primary E2B" --provider e2b
```

Save the returned `execb_*` id — you'll pass it to `dari deploy`.

## Examples

- [`hello-pi/`](hello-pi) — minimal Pi-harness bundle with one custom tool

## Running an example

From the repo root:

```bash
# 1. Validate the manifest
dari manifest validate hello-pi --json

# 2. Package + render a publish request without uploading
dari deploy hello-pi --dry-run --execution-backend-id execb_123

# 3. Run the local Node smoke test
cd hello-pi && npm install --no-package-lock && npm run smoke-test
```

When you're ready to publish for real, drop `--dry-run`:

```bash
dari deploy hello-pi --execution-backend-id execb_123
```

The first deploy creates the agent and its initial active version. Subsequent
deploys publish new versions behind the same stable agent URL.

## Bundle shape

Every example follows the same layout:

```
hello-pi/
├── dari.yml                 # manifest
├── Dockerfile               # runtime image
├── prompts/system.md        # referenced from instructions.system
├── src/                     # bundle source
├── smoke-test.js            # local sanity check
└── tools/
    └── repo_search/         # discovered custom tool
        ├── tool.yml
        ├── input.schema.json
        └── handler.ts
```

See https://docs.dari.dev/manifest for the full manifest schema.
