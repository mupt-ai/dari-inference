# Hello Pi Example

Minimal managed bundle targeting the `pi` harness. Exercises
`dari deploy --dry-run`.

From the repo root:

```bash
dari deploy hello-pi --dry-run
```

The bundle uses Dari-managed provider keys and E2B by default. Because the
manifest only sets `llm.model`, OpenAI models route to managed OpenAI and
Anthropic models route to managed Anthropic. Add stored credentials only if you
add explicit BYOK fields or sandbox secrets to `dari.yml`.
