import { expect, test } from "bun:test";
import { drainBackgroundTelemetry } from "@mupt-ai/dari-gateway/telemetry/background";
import { postChat, testState, routerBase, routerFetchMock, testModelConfig } from "./server_test_fixture";

function pricedRouter() {
  globalThis.fetch = routerFetchMock({ resolveResponse: {
    ...routerBase, evals: [], model_prices: { "openai/gpt-4.1-mini": { input: 1, output: 2 } }, model_configs: {
      "openai/gpt-4.1-mini": testModelConfig("openai/gpt-4.1-mini", { input: 1, output: 2 }, ["off"]),
    },
  } });
}

const usage = (total: number) => ({ input: 4, output: 2, cacheRead: 0, cacheWrite: 0, totalTokens: 6,
  cost: { input: total, output: 0, cacheRead: 0, cacheWrite: 0, total } });

test("Chat Completions returns OpenRouter-compatible usage.cost without telemetry lookup", async () => {
  pricedRouter();
  testState.providerUsageOverride = usage(0.0123);
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  expect(response.status).toBe(200);
  expect((await response.json()).usage.cost).toBe(0.0123);
});

test("SSE response prices survive a provider error and client retry", async () => {
  pricedRouter();
  for (const failed of [true, false]) {
    testState.streamEvents = () => (async function* () {
      yield { type: "text_delta", contentIndex: 0, delta: "hello" };
      yield { type: "done", message: { role: "assistant", stopReason: failed ? "error" : "stop",
        errorMessage: failed ? "provider interrupted" : undefined,
        usage: usage(failed ? 0.02 : 0.03), content: [{ type: "text", text: "hello" }] } };
    })();
    const response = await postChat({ model: "dari/routing", stream: true, messages: [{ role: "user", content: "hello" }] });
    const text = await response.text();
    const frames = text.split("\n").filter(l=>l.startsWith("data: {")).map(l=>JSON.parse(l.slice(6)));
    const terminal = frames.find(f=>f.usage);
    expect(terminal.usage.cost).toBe(failed ? 0.02 : 0.03);
    expect(terminal.choices[0].finish_reason).toBe(failed ? "error" : "stop");
    if (!failed) {
      await drainBackgroundTelemetry();
      const saved = JSON.parse(String(testState.ingestPayloads.at(-1)?.client_response_json));
      expect(saved.usage.cost).toBe(terminal.usage.cost);
    }
  }
});

test("unknown provider cost is explicit null, never a free request", async () => {
  testState.providerUsageOverride = { input: 4, output: 2, totalTokens: 6 };
  const response = await postChat({ model: "dari/routing", messages: [{ role: "user", content: "hello" }] });
  expect((await response.json()).usage.cost).toBeNull();
});
