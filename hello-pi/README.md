# Hello Pi Example

Minimal managed bundle targeting the `pi` harness. Exercises
`dari manifest validate` and `dari deploy --dry-run`.

From the repo root:

```bash
dari manifest validate hello-pi --json
dari deploy hello-pi --dry-run
```

The bundle references `OPENROUTER_API_KEY` via `llm.api_key_secret` — upload a
value with `dari credentials add OPENROUTER_API_KEY` before a real deploy.
