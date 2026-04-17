# Hello Pi Example

Minimal managed bundle targeting the `pi` harness. Exercises
`dari manifest validate` and `dari deploy --dry-run`.

From the repo root:

```bash
dari manifest validate hello-pi --json
dari deploy hello-pi --dry-run
```

The bundle declares `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` under `secrets:` —
upload values with `dari credentials add <NAME>` before a real deploy.
