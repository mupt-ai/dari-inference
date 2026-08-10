# Dari Router Core

`@mupt-ai/dari-router` puts multiple LLMs behind one endpoint. Declare models, provide a routing policy, and expose one web-standard handler for OpenAI Chat Completions and Anthropic Messages requests.

```text
OpenAI or Anthropic request
        │
        ▼
 Normalize and filter models
        │
        ▼
    Your policy chooses
        │
        ▼
 Pi AI or a custom executor
        │
        ▼
 Response in the input protocol
```

Pi AI is the bundled provider-client runtime. Custom executors replace it per-model when you need another SDK or transport. `createRouter` also ships pluggable lease storage, lifecycle hooks (`onSelection`, `onCompletion`, `onStreamClose`, `onError`), and opt-in cross-model fallback. [Dari's managed platform](https://docs.dari.dev/router/overview) provides a hosted endpoint with credentials, telemetry, billing, retries, and speculative routing.

## Install

```bash
bun add @mupt-ai/dari-router
# or
npm install @mupt-ai/dari-router
```

Requires Node.js 22.19+ or Bun. Source lives at [mupt-ai/dari-router-core](https://github.com/mupt-ai/dari-router-core), mirrored from the Dari monorepo.

## Quick Start

From a checkout of this repository:

```bash
bun install --frozen-lockfile
bun run example                  # credential-free, in-memory executor
OPENAI_API_KEY=... bun run example:pi  # real OpenAI call through Pi
```

## Minimal Router

```ts
import { createPiRuntime, createRouter } from "@mupt-ai/dari-router";

const pi = await createPiRuntime({ apiKey: process.env.OPENAI_API_KEY! });
const router = createRouter({
  runtime: pi,
  models: [pi.model("openai/gpt-5.4-mini"), pi.model("openai/gpt-5.4")],
  policy: ({ request, candidates }) => {
    const long = JSON.stringify(request.items).length > 500;
    return {
      model: candidates.find((c) => c.id === (long ? "openai/gpt-5.4" : "openai/gpt-5.4-mini"))?.id ?? candidates[0]!.id,
      reason: long ? "Longer requests use the larger model." : "Short requests use the fast model.",
    };
  },
});

Bun.serve({ port: 3000, fetch: router.fetch });
```

```bash
curl http://localhost:3000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model": "my-router", "messages": [{"role": "user", "content": "Explain cache locality."}]}'
```

The response includes `dari_routing` (`requested_model`, `selected_model`, `reasoning_effort`, `reason` — the same shape the managed Dari platform emits) and `X-Router-Selected-Model`. The incoming `model` is a caller-facing name — it doesn't force the policy's choice. The same handler also accepts `/v1/messages` for Anthropic.

## Documentation

- [Overview](https://docs.dari.dev/framework/overview)
- [Quickstart](https://docs.dari.dev/framework/quickstart)
- [Models](https://docs.dari.dev/framework/models)
- [Policies](https://docs.dari.dev/framework/policies)
- [Pi Runtime](https://docs.dari.dev/framework/pi-runtime)
- [Custom Executors](https://docs.dari.dev/framework/custom-executors)
- [Protocols And Streaming](https://docs.dari.dev/framework/protocols-and-streaming)
- [Auto Router](https://docs.dari.dev/framework/auto-router)
- [Speculative Routing](https://docs.dari.dev/framework/speculative-routing)
- [Decision Pipeline](https://docs.dari.dev/framework/decision-pipeline)

## Development

```bash
bun install --frozen-lockfile
bun run typecheck
bun test
bun run build
bun run example:dari-policy
bun run example:decision-pipeline
```

ESM package. Uses web-standard `Request`, `Response`, streams, and `AbortSignal`. Bun serves `router.fetch` directly; Node.js 22.19+ needs a Request/Response adapter.

## License

Apache-2.0. See [LICENSE](LICENSE).
