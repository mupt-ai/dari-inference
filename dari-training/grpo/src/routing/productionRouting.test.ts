import { createServer } from "node:http";

import { describe, expect, it } from "vitest";

import type { JsonObject } from "../types.js";
import {
  loadProductionRoutingExperiment,
  type ProductionInteractionRequest,
  type ProductionRoutingExperiment,
} from "./productionRouting.js";

const CHEAP = "openai/gpt-4.1-mini";
const STRONG = "openai/gpt-5.5";

function interaction(): ProductionInteractionRequest {
  return {
    sourceProtocol: "openai_chat",
    model: "dari/routing",
    items: [
      {
        type: "message",
        role: "system",
        content: [{ type: "text", text: "You are a coding agent." }],
        contentShape: "string",
      },
      {
        type: "message",
        role: "user",
        content: [
          { type: "text", text: "Fix the bug." },
          { type: "image", url: "data:image/png;base64,secret-bytes" },
        ],
        contentShape: "parts",
      },
    ],
    tools: [],
    parallelToolCalls: false,
    generation: {},
    stream: false,
  };
}

function credentials(strategy = "dari"): JsonObject {
  return {
    router_id: "rtr_test",
    organization_id: "org_test",
    api_key_id: null,
    attributed_user_id: null,
    enabled_models: [CHEAP, STRONG],
    provider_keys: { openai: "must-not-leak" },
    routing_strategy: strategy,
    default_reasoning_effort: "off",
    model_thinking_levels: {
      [CHEAP]: ["off"],
      [STRONG]: ["off"],
    },
    model_prices: {
      [CHEAP]: { input: 2, output: 9, cached_input: 0.2, cache_write: 0 },
      [STRONG]: { input: 2, output: 10, cached_input: 0.2, cache_write: 0 },
    },
    model_configs: {
      [CHEAP]: {
        provider: "openai",
        native_model_id: "gpt-4.1-mini",
        api: "openai-responses",
        base_url: "https://api.openai.com/v1",
        context_window: 128000,
        supported_thinking_levels: ["off"],
        average_output_tokens: { off: 800 },
        cost: { input: 2, output: 9, cached_input: 0.2, cache_write: 0 },
        supports_managed_key: false,
      },
      [STRONG]: {
        provider: "openai",
        native_model_id: "gpt-5.5",
        api: "openai-responses",
        base_url: "https://api.openai.com/v1",
        context_window: 128000,
        supported_thinking_levels: ["off"],
        average_output_tokens: { off: 800 },
        cost: { input: 2, output: 10, cached_input: 0.2, cache_write: 0 },
        supports_managed_key: false,
      },
    },
    evals: [
      {
        id: "evl_agent",
        name: "Agent Coding",
        description: "Agent coding reliability",
        min_score: 0,
        max_score: 100,
        scores: [
          { model_id: CHEAP, thinking_level: "off", score: 40 },
          { model_id: CHEAP, thinking_level: "high", score: 55 },
          { model_id: STRONG, thinking_level: "off", score: 90 },
          { model_id: "openai/not-offered", thinking_level: "off", score: 99 },
        ],
      },
    ],
    prefix_hits: [],
  };
}

interface ResolvedRouterRequest {
  path: string;
  token: string;
  body: unknown;
}

async function withResolvedRouter<T>(
  resolvedRouter: JsonObject,
  run: (
    experiment: ProductionRoutingExperiment,
    received: ResolvedRouterRequest,
  ) => Promise<T>,
): Promise<T> {
  const received: ResolvedRouterRequest = { path: "", token: "", body: undefined };
  const server = createServer((incoming, response) => {
    received.path = incoming.url ?? "";
    received.token = String(incoming.headers["x-dari-internal-token"] ?? "");
    const chunks: Buffer[] = [];
    incoming.on("data", (chunk: Buffer) => chunks.push(chunk));
    incoming.on("end", () => {
      received.body = JSON.parse(Buffer.concat(chunks).toString("utf8"));
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({
        ...resolvedRouter,
        public_eval_catalog: resolvedRouter["public_eval_catalog"] ?? [],
      }));
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (address === null || typeof address === "string") {
    throw new Error("test server did not bind a TCP port");
  }
  const previousUrl = process.env["DARI_BACKEND_INTERNAL_URL"];
  const previousToken = process.env["DARI_ROUTING_INTERNAL_TOKEN"];
  process.env["DARI_BACKEND_INTERNAL_URL"] = `http://127.0.0.1:${address.port}`;
  process.env["DARI_ROUTING_INTERNAL_TOKEN"] = "internal-test-token";
  try {
    const experiment = await loadProductionRoutingExperiment({
      routerId: "rtr_test",
      organizationId: "org_test",
      apiKey: "dak_test",
    });
    return run(experiment, received);
  } finally {
    if (previousUrl === undefined) delete process.env["DARI_BACKEND_INTERNAL_URL"];
    else process.env["DARI_BACKEND_INTERNAL_URL"] = previousUrl;
    if (previousToken === undefined) delete process.env["DARI_ROUTING_INTERNAL_TOKEN"];
    else process.env["DARI_ROUTING_INTERNAL_TOKEN"] = previousToken;
    await new Promise<void>((resolve, reject) =>
      server.close((error) => (error ? reject(error) : resolve()))
    );
  }
}

describe("production routing state", () => {
  it("uses production candidates, costs, eval matching, and selector serialization", async () => {
    const resolved = credentials();
    const state = await withResolvedRouter(
      resolved,
      async (experiment) => experiment.buildRoutingState({
        interaction: interaction(),
        evals: resolved["evals"] as JsonObject[],
      }),
    );

    expect(state.routing["candidates"]).toEqual([
      { model: CHEAP, reasoningEffort: "off" },
      { model: STRONG, reasoningEffort: "off" },
    ]);
    expect(state.routing["costEstimates"]).toEqual([
      expect.objectContaining({
        model: CHEAP,
        reasoning_effort: "off",
        pricing_known: true,
      }),
      expect.objectContaining({
        model: STRONG,
        reasoning_effort: "off",
        pricing_known: true,
      }),
    ]);
    expect(state.selectorInput["candidate_pairs"]).toEqual([
      { model: CHEAP, thinking_level: "off" },
      { model: STRONG, thinking_level: "off" },
    ]);
    expect(state.selectorInput["imported_evals"]).toEqual([
      expect.objectContaining({
        id: "evl_agent",
        scores: [
          expect.objectContaining({ model_id: CHEAP, thinking_level: "off", score: 40 }),
          expect.objectContaining({ model_id: STRONG, thinking_level: "off", score: 90 }),
        ],
      }),
    ]);

    const serialized = JSON.stringify(state);
    expect(serialized).toContain("<image omitted>");
    expect(serialized).not.toContain("secret-bytes");
    expect(serialized).not.toContain("must-not-leak");
  });

  it("loads the full public eval catalog once and builds states from explicit permutations", async () => {
    const publicCard = {
      id: "evl_public_agent",
      name: "Public Agent Coding",
      description: "Public coding-agent reliability benchmark.",
      min_score: 0,
      max_score: 100,
      source_id: "test",
      source_name: "Test Source",
      source_url: "https://example.test/benchmark",
      harness: "Test harness",
      updated_at: "2026-07-14T00:00:00Z",
      scores: [
        {
          model_id: CHEAP,
          thinking_level: "off",
          score: 45,
          notes: "Cheap upstream row",
          source_row_name: "Cheap",
          source_date: null,
          last_synced_at: "2026-07-14T00:00:00Z",
          sample_count: null,
        },
        {
          model_id: STRONG,
          thinking_level: "off",
          score: 92,
          notes: "Strong upstream row",
          source_row_name: "Strong",
          source_date: null,
          last_synced_at: "2026-07-14T00:00:00Z",
          sample_count: null,
        },
      ],
    };
    const resolved = credentials("custom");
    resolved["public_eval_catalog"] = [publicCard];
    await withResolvedRouter(resolved, async (experiment, received) => {
      expect(experiment.publicEvalCatalog).toEqual([publicCard]);
      expect(experiment.sourceRoutingStrategy).toBe("custom");
      const state = await experiment.buildRoutingState({
        interaction: interaction(),
        evals: experiment.publicEvalCatalog,
        candidates: [{ model: STRONG, reasoningEffort: "off" }],
        previousDecision: { model: STRONG, reasoningEffort: "off", reason: "prior turn" },
      });
      expect(state.selectorInput["previous_decision"]).toEqual({
        model: STRONG,
        thinking_level: "off",
        reason: "prior turn",
      });
      expect(state.selectorInput["imported_evals"]).toEqual([
        expect.objectContaining({
          id: "evl_public_agent",
          description: "Public coding-agent reliability benchmark.",
          scores: [
            expect.objectContaining({
              model_id: STRONG,
              thinking_level: "off",
              score: 92,
            }),
          ],
        }),
      ]);
      await expect(
        experiment.buildRoutingState({
          interaction: interaction(),
          evals: experiment.publicEvalCatalog,
          candidates: [{ model: CHEAP, reasoningEffort: "high" }],
        }),
      ).rejects.toThrow(`Candidate ${CHEAP}/high is not enabled on the router`);
      expect(received.path).toBe("/internal/routing/routers/rtr_test/resolve");
      expect(received.token).toBe("internal-test-token");
      expect(received.body).toEqual({
        api_key: "dak_test",
        include_public_eval_catalog: true,
      });
      expect(JSON.stringify(experiment)).not.toContain("must-not-leak");
    });
  });
});
