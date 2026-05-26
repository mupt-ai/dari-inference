# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Runnable example bundles for [Dari](https://dari.dev). Each subdirectory is a
minimal, self-contained agent project you can dry-run and publish with the
public `dari` CLI. End-user docs: https://docs.dari.dev.

The `docs-*` examples are mirrored from the Dari Docs agents at
https://github.com/mupt-ai/dari-docs/tree/main/agents.

**This directory is public.** It is force-pushed to
`mupt-ai/dari-dev-examples` via a subtree split on every push to `main`. Keep
everything here shippable to external users — no secrets, no internal URLs,
no references to backend internals.

## Bundle shape

Every example must follow the same layout so the `dari` CLI can package it:

```
<example>/
├── dari.yml                 # manifest (name, harness, instructions, sandbox, llm)
├── Dockerfile               # only needed when dari.yml sets `sandbox.dockerfile`
├── prompts/                 # files referenced by instructions.* in dari.yml
├── tools/<name>/tool.ts     # optional code-first custom tools
└── skills/<name>/SKILL.md   # optional Pi skills referenced from dari.yml
```

Canonical manifest schema: https://docs.dari.dev/manifest. Supported `harness`
values today: `pi`.

## Validating a change

From this directory:

```bash
dari deploy <example> --dry-run      # packages + renders publish request; no upload
dari deploy <example>                # real publish (requires dari auth login)
```

Always run at least `dari deploy <example> --dry-run` after editing any
`dari.yml`, prompt file, or tool handler. These examples are what new users
copy from, so a broken bundle here means broken onboarding.

## Adding a new example

- Keep it minimal — one capability per example, smallest useful prompt, one
  custom tool at most unless the example is specifically about multi-tool
  composition.
- Add the example to the list in `README.md` with a one-line description.
- Use managed defaults by omitting `llm.api_key_secret` and
  `sandbox.provider_api_key_secret` unless an example specifically demonstrates
  BYOK. Any explicit credential references in `dari.yml` must be documented in
  that example's `README.md`.
