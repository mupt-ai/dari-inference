# Hello Pi Example

Minimal managed bundle targeting the `pi` harness. Exercises
`dari manifest validate` and `dari deploy --dry-run`.

From the repo root:

```bash
dari manifest validate hello-pi --json
dari deploy hello-pi --dry-run
```

The bundle uses Dari-managed OpenRouter and E2B keys by default. Add stored
credentials only if you add explicit BYOK fields or sandbox secrets to
`dari.yml`.
