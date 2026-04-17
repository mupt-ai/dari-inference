# Hello Pi Example

Minimal managed bundle targeting the `pi` harness. Exercises
`dari manifest validate`, `dari deploy --dry-run`, and a local Node smoke test.

Pi deploys require an execution backend id. Create one once per org:

```bash
dari execution-backends create --name "Primary E2B" --provider e2b
```

Then from the repo root:

```bash
dari manifest validate hello-pi --json
dari deploy hello-pi --dry-run --execution-backend-id execb_123
cd hello-pi && npm install --no-package-lock && npm run smoke-test
```

The bundle declares `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` under `secrets:` —
upload values with `dari credentials add <NAME>` before a real deploy.
