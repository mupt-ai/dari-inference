import { afterAll, beforeAll, expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { createGatewayExecutor, createRouter, type RoutingPolicy } from "@mupt-ai/dari-router";

// The target layering end to end: dari-router selects, the real dari-gateway
// executes the pinned model, and the gateway calls a local stand-in for an
// OpenAI-compatible provider. The gateway runs as its own process from its
// published entrypoint; no paid provider is called.
type UpstreamCall = { model: string; stream: boolean };

const upstreamCalls: UpstreamCall[] = [];
const failingModels = new Set<string>();
let upstream: ReturnType<typeof Bun.serve>;
let gateway: ReturnType<typeof Bun.spawn>;
let gatewayUrl: string;

beforeAll(async () => {
  upstream = Bun.serve({
    port: 0,
    async fetch(request) {
      if (request.method === "GET" && new URL(request.url).pathname === "/v1/models") {
        return request.headers.get("authorization") === "Bearer local-secret"
          ? Response.json({ data: [] })
          : Response.json({ error: { message: "invalid key" } }, { status: 401 });
      }
      const body = await request.json() as { model: string; stream?: boolean };
      upstreamCalls.push({ model: body.model, stream: body.stream === true });
      if (failingModels.has(body.model)) {
        return Response.json({ error: { message: "upstream unavailable" } }, { status: 500 });
      }
      return completionResponse(body.model, body.stream === true);
    },
  });
  const dir = mkdtempSync(join(tmpdir(), "router-over-gateway-"));
  const configPath = join(dir, "dari-gateway.yaml");
  // The gateway's own default would serve model-a first; the router pins
  // model-b, so serving model-b proves the gateway executed the router's
  // choice instead of selecting.
  writeFileSync(configPath, `
routers:
  default:
    models:
      - id: local/model-a
        thinking: [off]
      - id: local/model-b
        thinking: [off]
    retries: 0
providers:
  local:
    baseUrl: http://127.0.0.1:${upstream.port}/v1
    apiKeyEnv: LOCAL_API_KEY
`);
  // PORT=0 lets the OS assign the port; the startup log reports it. Probing
  // for a free port first races with other processes binding it.
  gateway = Bun.spawn(["bun", Bun.resolveSync("@mupt-ai/dari-gateway/self_host/main", import.meta.dir)], {
    env: {
      PATH: process.env.PATH ?? "",
      DARI_GATEWAY_KEYS: "gw-key",
      DARI_GATEWAY_CONFIG: configPath,
      DARI_GATEWAY_DB: join(dir, "gateway.db"),
      LOCAL_API_KEY: "local-secret",
      PORT: "0",
    },
    stdout: "pipe",
    stderr: "inherit",
  });
  const line = await waitForLine(gateway.stdout as ReadableStream<Uint8Array>, "dari-gateway listening");
  const { port } = JSON.parse(line.slice(line.indexOf("{"))) as { port: number };
  gatewayUrl = `http://127.0.0.1:${port}`;
});

afterAll(async () => {
  gateway.kill();
  await gateway.exited;
  await upstream.stop(true);
});

function routerPreferring(modelId: string, fallback = false) {
  const policy: RoutingPolicy = ({ candidates }) => ({
    model: candidates.find((candidate) => candidate.id === modelId)?.id ?? candidates[0]!.id,
    reason: `Prefer ${modelId}.`,
  });
  return createRouter({
    models: [
      { id: "local/model-a", executor: "gateway", reasoningEfforts: ["off"], capabilities: { streaming: true } },
      { id: "local/model-b", executor: "gateway", reasoningEfforts: ["off"], capabilities: { streaming: true } },
    ],
    executors: {
      gateway: createGatewayExecutor({ baseUrl: gatewayUrl, apiKey: "gw-key", defaultMaxOutputTokens: 1024 }),
    },
    policy,
    ...(fallback ? { fallback: { enabled: true } } : {}),
  });
}

test("the gateway executes the model the router selected", async () => {
  upstreamCalls.length = 0;
  const response = await routerPreferring("local/model-b").fetch(new Request("http://router.local/v1/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
  }));

  expect(response.status).toBe(200);
  const body = await response.json() as Record<string, any>;
  expect(body.choices[0].message.content).toBe("served by model-b");
  expect(body.dari_routing.selected_model).toBe("local/model-b");
  expect(upstreamCalls.map((call) => call.model)).toEqual(["model-b"]);
});

test("Anthropic clients stream through the router and the gateway", async () => {
  upstreamCalls.length = 0;
  const response = await routerPreferring("local/model-a").fetch(new Request("http://router.local/v1/messages", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      model: "dari/routing",
      max_tokens: 64,
      stream: true,
      messages: [{ role: "user", content: "hello" }],
    }),
  }));

  expect(response.status).toBe(200);
  const text = await response.text();
  expect(text).toContain("served by model-a");
  expect(text).toContain("event: message_stop");
  expect(upstreamCalls).toEqual([{ model: "model-a", stream: true }]);
});

test("cross-model failover belongs to the router", async () => {
  upstreamCalls.length = 0;
  failingModels.add("model-b");
  try {
    const response = await routerPreferring("local/model-b", true).fetch(new Request("http://router.local/v1/chat/completions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] }),
    }));

    expect(response.status).toBe(200);
    const body = await response.json() as Record<string, any>;
    expect(body.choices[0].message.content).toBe("served by model-a");
    // The gateway tried only the pinned model; the router chose the fallback.
    expect(upstreamCalls.map((call) => call.model)).toEqual(["model-b", "model-a"]);
  } finally {
    failingModels.delete("model-b");
  }
});

function completionResponse(model: string, stream: boolean): Response {
  const text = `served by ${model}`;
  const usage = { prompt_tokens: 5, completion_tokens: 3, total_tokens: 8 };
  if (!stream) {
    return Response.json({
      id: "chatcmpl-1",
      object: "chat.completion",
      created: 0,
      model,
      choices: [{ index: 0, message: { role: "assistant", content: text }, finish_reason: "stop" }],
      usage,
    });
  }
  const chunks = [
    { choices: [{ index: 0, delta: { role: "assistant", content: text }, finish_reason: null }] },
    { choices: [{ index: 0, delta: {}, finish_reason: "stop" }] },
    { choices: [], usage },
  ].map((chunk) => `data: ${JSON.stringify({ id: "chatcmpl-1", object: "chat.completion.chunk", created: 0, model, ...chunk })}\n\n`);
  return new Response(`${chunks.join("")}data: [DONE]\n\n`, {
    headers: { "content-type": "text/event-stream" },
  });
}

async function waitForLine(stream: ReadableStream<Uint8Array>, marker: string): Promise<string> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let output = "";
  for (;;) {
    const line = output.split("\n").find((candidate) => candidate.includes(marker) && candidate.includes("}"));
    if (line !== undefined) {
      reader.releaseLock();
      // Keep draining so request logs never block the child on a full pipe.
      void stream.pipeTo(new WritableStream());
      return line;
    }
    const { value, done } = await reader.read();
    if (done) throw new Error(`Gateway exited before "${marker}":\n${output}`);
    output += decoder.decode(value, { stream: true });
  }
}
