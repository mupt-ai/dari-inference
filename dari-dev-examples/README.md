# dari-dev-examples

Runnable example bundles for [Dari](https://dari.dev) — a control plane for
durable agent APIs. Each example is a minimal, self-contained project you can
dry-run and publish with the `dari` CLI.

Full docs: https://docs.dari.dev

## Setup

### 1. Install the CLI

```bash
curl -fsSL https://raw.githubusercontent.com/mupt-ai/dari-cli/main/install.sh | bash
```

If you prefer Homebrew, run `brew install mupt-ai/tap/dari` instead.

### 2. Log in

```bash
dari auth login
```

This opens a browser, bootstraps a personal org on first login, and caches an
org API key locally.

### 3. Store runtime credentials when needed

Examples use Dari-managed model-provider and E2B keys by default. For OpenAI
or Anthropic models, leave `llm.base_url` and `llm.api_key_secret` out of
`dari.yml`; a model such as `openai/gpt-4.1-mini` uses managed OpenAI, and a
model such as `anthropic/claude-sonnet-4-5-20250929` uses managed Anthropic.
Upload credentials only when an example references explicit BYOK fields
(`llm.api_key_secret`, `sandbox.provider_api_key_secret`) or names under
`sandbox.secrets`:

```bash
dari credentials add MY_API_KEY
dari credentials list
```

## Examples

- [`hello-pi/`](hello-pi) — minimal Pi-harness bundle with one custom tool
- [`gcs-workspace-pi/`](gcs-workspace-pi) — minimal Pi-harness bundle that mounts a named GCS binding as `/workspace`

## Running an example

From the repo root:

```bash
# Package + render a publish request without uploading
dari deploy hello-pi --dry-run
```

When you're ready to publish for real, drop `--dry-run`:

```bash
dari deploy hello-pi
```

The first deploy creates the agent and its initial active version. Subsequent
deploys publish new versions behind the same stable agent URL.

## Bundle shape

Every example follows the same layout:

```
hello-pi/
├── dari.yml                 # manifest
├── prompts/system.md        # referenced from instructions.system
└── tools/
    └── repo_search/         # discovered custom tool
        ├── tool.yml
        ├── input.schema.json
        └── handler.ts
```

See https://docs.dari.dev/manifest for the full manifest schema.
