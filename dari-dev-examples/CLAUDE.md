# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Runnable example bundles for [Dari](https://dari.dev). Each subdirectory is a
minimal, self-contained agent project you can dry-run and publish with the
public `dari` CLI. End-user docs: https://docs.dari.dev.

**This directory is public.** It is force-pushed to
`mupt-ai/dari-dev-examples` via a subtree split on every push to `main`. Keep
everything here shippable to external users — no secrets, no internal URLs,
no references to backend internals.

## Bundle shape

New Dari Agent examples should be normal Flue projects:

```
<example>/
├── dari.yml                 # name plus optional sandbox.env/secrets
├── package.json
└── agents/<name>.ts
```

Canonical Flue bundle shape is documented in the Dari CLI README and mirrored by these examples.
Use `sandbox.secrets` only for secret names that the example README tells the
user to store with `dari credentials add`; never commit secret values.

## Validating a change

From this directory:

```bash
dari deploy <example> --dry-run      # packages + renders publish request; no upload
dari deploy <example>                # real publish (requires dari auth login)
```

Always run at least `dari deploy <example> --dry-run` after editing any
`dari.yml`, agent file, prompt file, or tool handler. These examples are what
new users copy from, so a broken bundle here means broken onboarding.

## Adding a new example

- Keep it minimal — one capability per example.
- Add the example to the list in `README.md` with a one-line description.
- Keep Flue behavior in `agents/<name>.ts`; keep `dari.yml` to `name` plus optional `sandbox.env`/`sandbox.secrets`.
- Document every declared secret in the example README and never include real values.
