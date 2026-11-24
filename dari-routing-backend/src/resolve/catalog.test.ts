import { afterEach, describe, expect, test } from "bun:test";
import { existsSync } from "node:fs";
import { join } from "node:path";

import { adminSql, describeWithDatabase, seedOrganization, writerSql } from "../db/test_support";
import {
  GATEWAYS,
  GatewayPriceFeed,
  builtInCatalogEntries,
  builtInOfferings,
  executionConfigFromEntry,
  gatewayModelPrice,
  routerModelExecutionConfigs,
  setGatewayPriceFeedsForTests,
  withLiveGatewayPrices,
  type ModelCost,
} from "./catalog";

const BACKEND = join(import.meta.dir, "../../../dari-backend");
const PARITY = process.env.DARI_ROUTING_CATALOG_PARITY !== "0" && existsSync(BACKEND) && Bun.which("uv") !== null;

const DUMP = `
import dataclasses, json
from agent_host.application.routing_model_catalog.loader import built_in_router_model_offerings
def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k not in ("cached_input_set", "cache_write_set")}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value
print(json.dumps([clean(dataclasses.asdict(e)) for e in built_in_router_model_offerings()]))
`;

describe.skipIf(!PARITY)("catalog parity with the control plane", () => {
  test("built-in offerings equal Python's", () => {
    const result = Bun.spawnSync(["uv", "run", "python", "-c", DUMP], { cwd: BACKEND, stderr: "pipe" });
    if (result.exitCode !== 0) throw new Error(result.stderr.toString());
    expect(JSON.parse(JSON.stringify(builtInOfferings()))).toEqual(JSON.parse(result.stdout.toString()));
  }, 120_000);
});

const openRouter = GATEWAYS.get("openrouter")!;
const vercel = GATEWAYS.get("vercel-ai-gateway")!;

describe("gateway prices", () => {
  afterEach(() => setGatewayPriceFeedsForTests(null));

  test("per-token rates become exact per-million rates, and unusable prices drop", () => {
    expect(gatewayModelPrice(openRouter, {
      prompt: "0.0000007", completion: "0.0000021", input_cache_read: "0.00000005", input_cache_write: "0",
    })).toEqual({ input: 0.7, output: 2.1, cached_input: 0.05, cache_write: 0, tiers: [] });
    expect(gatewayModelPrice(openRouter, { prompt: "not-a-number", completion: "1" })).toBeNull();
    expect(gatewayModelPrice(openRouter, { prompt: "-1", completion: "1" })).toBeNull();
    expect(gatewayModelPrice(openRouter, { prompt: "0", completion: "0.000002" })).toBeNull();
  });

  test("context tiers: OpenRouter overrides without time windows, Vercel ranged rates", () => {
    expect(gatewayModelPrice(openRouter, {
      prompt: "0.000004",
      completion: "0.000020",
      overrides: [
        { min_prompt_tokens: 272000, prompt: "0.000008", completion: "0.000030", input_cache_read: "0.0000008" },
        { utc_days: ["saturday"], prompt: "0.000001" },
      ],
    })!.tiers).toEqual([{ input_tokens_above: 272000, input: 8, output: 30, cached_input: 0.8, cache_write: null }]);
    expect(gatewayModelPrice(vercel, {
      input: "0.000001",
      output: "0.000002",
      input_tiers: [{ cost: "0.000002", min: 200001 }],
    })!.tiers).toEqual([{ input_tokens_above: 200000, input: 2, output: 2, cached_input: null, cache_write: null }]);
  });

  test("a feed caches within its interval and serves the last good prices after a failure", async () => {
    let calls = 0;
    const responses = [
      Response.json({ data: [{ id: "OK/Model", pricing: { prompt: "1", completion: "1" } }] }),
      new Response("down", { status: 503 }),
    ];
    const feed = new GatewayPriceFeed(openRouter, (async () => responses[calls++]!), 0);
    expect([...(await feed.prices()).keys()]).toEqual(["ok/model"]);
    expect([...(await feed.prices()).keys()]).toEqual(["ok/model"]);
    expect(calls).toBe(2);
    const cached = new GatewayPriceFeed(openRouter, (async () => {
      calls++;
      return Response.json({ data: [{ id: "a", pricing: { prompt: "1", completion: "1" } }] });
    }));
    await cached.prices();
    await cached.prices();
    expect(calls).toBe(3);
  });

  test("gateway configs take live prices, keeping positive snapshot cache rates; providers keep snapshots", async () => {
    const gatewayEntry = builtInOfferings().find((entry) => entry.provider === "openrouter")!;
    const providerEntry = builtInCatalogEntries().find((entry) => !GATEWAYS.has(entry.provider))!;
    const live: ModelCost = { input: 9, output: 19, cached_input: 0, cache_write: null, tiers: [] };
    setGatewayPriceFeedsForTests(new Map([
      ["openrouter", { prices: async () => new Map([[gatewayEntry.native_model_id!.toLowerCase(), live]]) }],
    ]));
    const snapshot = executionConfigFromEntry(gatewayEntry);
    const configs = await withLiveGatewayPrices({ gw: snapshot, own: executionConfigFromEntry(providerEntry) });
    expect(configs.gw!.cost).toEqual({
      ...snapshot.cost,
      input: 9,
      output: 19,
      cached_input: snapshot.cost.cached_input,
      cache_write: snapshot.cost.cache_write,
    });
    expect(configs.own!.cost).toEqual(providerEntry.cost);
  });
});

describeWithDatabase("router model execution configs", () => {
  test("an organization's custom model resolves from its catalog row after built-ins", async () => {
    const admin = adminSql();
    const sql = await writerSql();
    try {
      const { organizationId } = await seedOrganization(admin);
      await admin`
        INSERT INTO routing_model_catalog_entries
          (catalog_entry_id, id, organization_id, provider, display_name, native_model_id, base_url, api,
           context_window, supported_thinking_levels, supports_managed_key, input_cost_per_mtok, output_cost_per_mtok)
        VALUES (${`${organizationId}:acme/coder`}, 'acme/coder', ${organizationId}, 'acme', 'Acme Coder', 'coder-1',
          'https://llm.acme.test/v1', NULL, 128000, ${JSON.stringify(["High", "low"])}::jsonb, false, 1.5, 4)
      `;
      const builtIn = builtInCatalogEntries()[0]!;
      const configs = await routerModelExecutionConfigs(sql, ["acme/coder", builtIn.id, " "], {
        organizationId,
        modelProviders: { "acme/coder": "acme", [builtIn.id]: builtIn.provider },
      });
      expect(Object.keys(configs)).toEqual([builtIn.id, "acme/coder"]);
      expect(configs["acme/coder"]).toMatchObject({
        provider: "acme",
        native_model_id: "coder-1",
        api: "openai-completions",
        base_url: "https://llm.acme.test/v1",
        supported_thinking_levels: ["high", "low"],
        supports_managed_key: false,
        cost: { input: 1.5, output: 4, cached_input: null, cache_write: null, tiers: [] },
      });
      await expect(routerModelExecutionConfigs(sql, ["acme/coder"], {
        organizationId,
        modelProviders: { "acme/coder": "openai" },
      })).rejects.toThrow("only available through");
    } finally {
      await sql.close();
      await admin.close();
    }
  });
});
