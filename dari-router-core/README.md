# Dari Router Framework

`@mupt-ai/dari-router` is a TypeScript framework for putting multiple LLMs behind one endpoint. Declare candidate models, choose a routing policy, and serve OpenAI Chat Completions or Anthropic Messages through a web-standard handler.

## Install

```bash
npm install @mupt-ai/dari-router
```

Or with Bun:

```bash
bun add @mupt-ai/dari-router
```

The package is ESM and requires Node.js 22.19 or later, or Bun. The example below uses Bun; with Node.js, pass the same `router.fetch` handler to a web framework or adapter that supports standard `Request` and `Response` objects.

## Quick Start

Create `server.ts`:

```ts
import { createPiRuntime, createRouter } from "@mupt-ai/dari-router";

const apiKey = process.env.OPENAI_API_KEY;
if (!apiKey) throw new Error("OPENAI_API_KEY is required");

const pi = await createPiRuntime({ apiKey });
const router = createRouter({
  runtime: pi,
  models: [
    pi.model("openai/gpt-5.4-mini"),
    pi.model("openai/gpt-5.4"),
  ],
  policy: ({ request, candidates }) => {
    const preferred = JSON.stringify(request.items).length > 500
      ? "openai/gpt-5.4"
      : "openai/gpt-5.4-mini";
    const selected = candidates.find((candidate) => candidate.id === preferred)
      ?? candidates[0]!;
    return { model: selected.id, reason: "Use the larger model for longer prompts." };
  },
});

Bun.serve({ port: 3000, fetch: router.fetch });
```

```bash
OPENAI_API_KEY="your-key" bun run server.ts
```

Then send a request:

```bash
curl http://localhost:3000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"my-router","messages":[{"role":"user","content":"Explain cache locality."}]}'
```

The response includes the selected model in `dari_routing` and the `X-Router-Selected-Model` header. The same handler accepts Anthropic Messages requests at `/v1/messages`.

## Choose How To Route And Execute

A policy receives the normalized request and the models that can satisfy it, then returns the model to use. It can be a synchronous heuristic, an asynchronous service, an LLM selector created with `createDariRoutingPolicy()`, or Dari's hosted policy created with `createAutoRouter()`.

The included Pi runtime is the provider adapter: it turns a selected model into a provider API call using credentials supplied by your application. Custom executors let individual models use another SDK or transport. The framework also supports capability filtering, streaming, lifecycle hooks, multi-turn leases, and opt-in cross-model fallback.

Read the [Dari Router Framework documentation](https://docs.dari.dev/framework/overview) for models, policies, protocols, custom executors, and production operations.

## Contributing From Source

These commands are for contributors working in a source checkout; they are not package scripts available after npm installation.

```bash
bun install --frozen-lockfile
bun run typecheck
bun test
bun run build
```

## License

Apache-2.0. See [LICENSE](LICENSE).
