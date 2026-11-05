<h1 align="center">Dari Router</h1>

---

<p align="center">
  <strong>Route each request to a model you choose, behind one endpoint.</strong><br>
  A TypeScript framework that puts several language models behind one web-standard <code>fetch</code> handler. It accepts OpenAI Chat Completions and Anthropic Messages requests, lets a policy choose an eligible model, and runs that model through an executor you control.
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/@mupt-ai/dari-router"><img src="https://img.shields.io/badge/npm-Install-CB3837?style=for-the-badge&logo=npm&logoColor=white" alt="Install from npm"></a>
  <a href="https://docs.dari.dev/framework/quickstart"><img src="https://img.shields.io/badge/Docs-Quickstart-0f9d76?style=for-the-badge" alt="Read the quickstart"></a>
  <a href="https://docs.dari.dev/framework/overview"><img src="https://img.shields.io/badge/Docs-Framework-111111?style=for-the-badge" alt="Read the framework documentation"></a>
</p>

<p align="center">
  <a href="https://www.npmjs.com/package/@mupt-ai/dari-router"><img src="https://img.shields.io/npm/v/@mupt-ai/dari-router" alt="npm version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/mupt-ai/dari-router" alt="License: Apache-2.0"></a>
</p>

> [!WARNING]
> `@mupt-ai/dari-router` is pre-1.0. Its APIs may change between minor versions.

## How it works

A router is three pieces you supply, plus the HTTP surface that ties them together:

- **Models** declare candidates: an ID, the reasoning levels they accept, and capabilities such as image input, tool use, structured output, and streaming.
- **Policies** choose one eligible model per request. A policy can be a local function, a service you run, the deterministic policy in `/policy-engine`, or Dari's hosted [Auto Router](#hosted-auto-router).
- **Executors** call the chosen model. Use the built-in [Pi AI runtime](#use-pi-ai-models) for models in its catalog, or implement `RouterExecutor` for any SDK.

`router.fetch` accepts `POST /v1/chat/completions` and `POST /v1/messages` and responds in the same protocol as the request. Each response reports the routing decision in two places: the `dari_routing` field of the body, and the `X-Router-Selected-Model` and `X-Router-Reasoning-Effort` headers.

Your application keeps its own provider credentials, persistence, and infrastructure. The framework does not choose a provider for you.

## Install

```bash
npm install @mupt-ai/dari-router
```

Requires Node.js 22.19 or later, or Bun. The package is ESM.

`@mupt-ai/pi-ai` is an optional peer dependency. Install it only if you use `createPiRuntime`:

```bash
npm install @mupt-ai/pi-ai
```

## Quick start

This server routes between one model and serves a canned reply, so it needs no provider key:

```ts
// server.ts
import { createRouter, type RouterExecutor } from "@mupt-ai/dari-router";

const executor: RouterExecutor = {
  execute({ model }) {
    return {
      type: "complete",
      output: {
        content: [{ type: "text", text: `Served by ${model.id}` }],
        finishReason: "stop",
      },
    };
  },
};

const router = createRouter({
  models: [{ id: "demo/model", executor: "demo" }],
  executors: { demo: executor },
  policy: ({ candidates }) => ({
    model: candidates[0]!.id,
    reason: "Use the only eligible candidate.",
  }),
});

Bun.serve({ port: 3000, fetch: router.fetch });
```

Start it and send a request:

```bash
bun run server.ts

curl -s http://localhost:3000/v1/chat/completions \
  -H 'content-type: application/json' \
  -d '{"model":"dari/routing","messages":[{"role":"user","content":"hi"}]}'
```

The response contains `"content":"Served by demo/model"` and a `dari_routing` object with `"selected_model":"demo/model"`. Send the same body to `/v1/messages` with `max_tokens` set to receive an Anthropic Messages response instead.

To see the routing and executor path without a server, run the offline example from a checkout of this repository:

```bash
bun run example
```

## Use Pi AI models

`createPiRuntime` executes models from the [`@mupt-ai/pi-ai`](https://www.npmjs.com/package/@mupt-ai/pi-ai) catalog. The catalog available to you depends on the installed `@mupt-ai/pi-ai` version, so check that a model ID resolves before relying on it.

```ts
import { createPiRuntime, createRouter } from "@mupt-ai/dari-router";

const pi = await createPiRuntime({ apiKey: process.env.OPENAI_API_KEY! });

const router = createRouter({
  executor: pi,
  models: [pi.model("openai/gpt-6-luna"), pi.model("openai/gpt-6.1-sol")],
  policy: ({ candidates }) => ({ model: candidates[0]!.id }),
});

Bun.serve({ port: 3000, fetch: router.fetch });
```

The runtime does not read environment variables. Your application supplies credentials, either as a string or as a callback that receives the provider and model being called:

```ts
const pi = await createPiRuntime({
  apiKey: ({ provider }) => {
    const key = provider === "fireworks"
      ? process.env.FIREWORKS_API_KEY
      : process.env.OPENAI_API_KEY;
    if (!key) throw new Error(`Missing API key for ${provider}`);
    return key;
  },
});
```

The callback also receives `model`, `api`, and `purpose` (`"execution"` or `"selector"`).

### Models served by a different provider

A canonical model ID names the model's owner, such as `deepseek-ai/DeepSeek-V4.1-Flash-1017`. When a different service runs it, pass that service as `provider` and its Pi catalog ID as `providerModelId`:

```ts
const deepseek = pi.model("deepseek-ai/DeepSeek-V4.1-Flash-1017", {
  provider: "fireworks",
  providerModelId: "accounts/fireworks/models/deepseek-v4p1-flash-1017",
});
```

Without explicit metadata, the provider is inferred from the ID prefix, so `openai/gpt-6-luna` runs on `openai`.

## Hosted Auto Router

`createAutoRouter` is a hosted policy. You keep the router and executors; Dari makes the selection:

```ts
import { createAutoRouter, createPiRuntime, createRouter } from "@mupt-ai/dari-router";

const pi = await createPiRuntime({
  apiKey: ({ provider }) => {
    const key = process.env[`${provider.toUpperCase()}_API_KEY`];
    if (!key) throw new Error(`Missing ${provider.toUpperCase()}_API_KEY`);
    return key;
  },
});

const router = createRouter({
  executor: pi,
  models: [pi.model("openai/gpt-6-luna"), pi.model("anthropic/claude-fable-5-1")],
  policy: createAutoRouter({ apiKey: process.env.DARI_API_KEY! }),
});
```

- It requires a Dari API key with billing enabled. Each selection call is billed to your organization.
- The selection request sends the conversation and eligible candidates to Dari. Provider credentials, request metadata, and user identity are not sent. Readable message content, tool arguments and results, and readable reasoning may be. Review this before enabling it for sensitive traffic.
- Provider calls still happen in your process, with your credentials.

For a fully hosted endpoint, with Dari handling credentials and execution too, see the [Managed Router](https://docs.dari.dev/router/overview). Runnable managed manifests are in [`examples/managed/`](examples/managed/).

## Operations

`createRouter` accepts optional operational settings:

- **`leaseStore`** keeps a policy's selection for a `cacheKey` (OpenAI `prompt_cache_key`) so later turns stay on the same model without calling the policy again. The default store is in memory with a 30-minute TTL. Inject a persistent store to share leases across processes.
- **`fallback`** retries an eligible alternate model when the primary executor fails.
- **`hooks`** receive selection and request events for telemetry, billing, or logging. They are fire-and-forget.

`router.evaluatePolicy()` previews a decision without touching leases or hooks. `router.select()` makes the same lease-aware selection that `router.fetch()` uses. See the [operations guide](https://docs.dari.dev/framework/operations) for details.

## Advanced subpaths

The root export is the framework. These subpaths expose the parts it is built from. Most applications do not need them.

**`@mupt-ai/dari-router/policy-engine`** is deterministic and has no Pi dependency at runtime. It contains route preparation and finalization (`prepareRoute`, `finalizeRoute`), cache-aware evidence, selector parsing, anonymous actions, and the optional Dari policy:

```ts
import { prepareRoute, finalizeRoute } from "@mupt-ai/dari-router/policy-engine";
```

**`@mupt-ai/dari-router/protocols`** provides pure OpenAI Chat Completions and Anthropic Messages adapters (`openAIChatRequest`, `openAIChatResponse`, `anthropicRequest`, `anthropicResponse`), plus helpers for continuation and reasoning state.

**`@mupt-ai/dari-router/eval-score-imputation`** is browser-safe and needs neither Pi AI nor provider SDKs. It estimates missing benchmark scores across reasoning levels:

```ts
import {
  createThinkingLevelRatios,
  resolveRouterEvalScore,
} from "@mupt-ai/dari-router/eval-score-imputation";
```

Imputation learns a separate thinking-level graph for each model owner (the canonical ID namespace, such as `openai` or `anthropic`), not for each serving provider. Measured scores and calibration data are never changed. Estimated scores are made nondecreasing with reasoning effort. The graph algorithm lives in `src/thinking_level_graph.ts`, and eval parsing and normalization live in `src/eval_score_imputation.ts`.

The `dari-gateway` package builds on this package's `/policy-engine` and `/protocols` subpaths and imports `RouterFrameworkError` from the root entry. It does not use `createRouter`.

## Examples

The [`examples/`](examples/) directory holds runnable TypeScript examples:

| Script | Entry point | Needs |
| --- | --- | --- |
| `bun run example` | `examples/create_router.ts` | Nothing. Runs in-process. |
| `bun run example:decision-pipeline` | `examples/basic_route.ts` | Nothing. Scripted selector. |
| `bun run example:dari-policy` | `examples/dari_policy.ts` | Nothing. Scripted selector and local executor. |
| `bun run example:lease-stores` | `examples/lease_stores.ts` | Nothing. In-file fake stores. |
| `bun run example:pi` | `examples/pi_runtime.ts` | `OPENAI_API_KEY` |

`examples/auto_router.ts` shows the hosted Auto Router and needs a Dari API key.

## Development

```bash
bun install --frozen-lockfile
bun run typecheck
bun test
bun run build
bun run test:package   # builds, packs, and smoke-tests the package in a clean consumer
```

Releases are published from the public mirror of this package; see [RELEASING.md](RELEASING.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
