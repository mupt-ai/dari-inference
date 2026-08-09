# Managed Router Examples

Runnable examples for Dari's managed router path. The framework path is maintained separately in `dari-router-core/examples/`.

This directory is public and mirrored to `mupt-ai/dari-dev-examples`. Do not put secrets, internal URLs, or private implementation details here.

## Bundle Shape

Each example is a self-contained directory with:

```text
<example>/
├── README.md
└── router.yml
```

`router.yml` is a managed-router manifest consumed by `dari router create`. It is not an application runtime or framework configuration file.

Supported manifest fields include:

- `name`
- `enabled_models`
- `provider_key_sources`
- `provider_key_envs`
- `provider_keys` (avoid committing values)
- `routing_strategy`
- `custom_config`
- `model_thinking_levels`
- `fast_models`
- `eval_ids`

Use `provider_key_envs` for BYOK examples so credentials stay outside the repository. Use `provider_key_sources: {provider: managed}` when the organization uses Dari-managed provider keys.

## Validation

After editing a manifest, inspect it with the CLI and create it against the intended organization:

```bash
dari auth login
dari router models
dari router create <example>/router.yml
```

The CLI strictly parses and validates manifest fields before sending the create request. There is no router-create dry-run flag; use a test organization/router when validating changes. Do not use deploy, session, agent, Flue, or sandbox workflows here.

## Adding An Example

- Keep one managed-router concept per example.
- Add the example to the root `README.md`.
- Use current model IDs from `dari router models`.
- Never commit provider credentials or organization-specific eval IDs.
- Explain required environment variables and organization setup in the example README.
