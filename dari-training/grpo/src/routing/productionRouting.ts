import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";

import { jsonRecord, requiredString } from "@mupt-ai/dari-router/policy-engine";

import { getCodexAccessToken } from "../models/codexAuth.js";
import type { JsonObject, JsonValue } from "../types.js";

const ROUTED_RUNTIME_MODULE = "@dari/routing-backend/routed-runtime";

export interface ProductionRoutingState {
  routing: JsonObject;
  selectorInput: JsonObject;
}

export interface ProductionRoutingCandidate extends JsonObject {
  model: string;
  reasoningEffort: string;
}

export interface ProductionRoutingPreviousDecision extends ProductionRoutingCandidate {
  reason: string;
}

// The production runtime is loaded dynamically, so training owns a JSON-only
// view of the canonical interaction fields it emits across that boundary.
export interface ProductionInteractionRequest extends JsonObject {
  sourceProtocol: "openai_chat";
  model: "dari/routing";
  items: JsonObject[];
  tools: JsonObject[];
  parallelToolCalls: false;
  generation: JsonObject;
  promptCacheKey?: string;
  stream: false;
  metadata?: JsonObject;
}

export interface ProductionSelectorRun extends JsonObject {
  decision: {
    selectedModel: string;
    reasoningEffort: string;
    reason: string;
  };
  fallbackDecision?: {
    selectedModel: string;
    reasoningEffort: string;
    reason: string;
  };
  selectorModel: string;
  candidates: ProductionRoutingCandidate[];
  selectorInput: JsonObject;
  selectorRequest: JsonObject;
  outputText: string;
  usage: JsonObject | null;
  latencyMs: number;
}

export interface ProductionSelectorAdapterArgs {
  messages: JsonObject[];
  candidates: ProductionRoutingCandidate[];
  evals?: JsonObject[];
  previousDecision?: ProductionRoutingPreviousDecision;
  costEstimates?: JsonObject[];
  customRules?: JsonObject[];
  defaultTarget?: JsonObject | null;
  sessionId?: string;
  modelFallbackEnabled?: boolean;
  fallbackRequiresDifferentProvider?: boolean;
  selectorModel: string;
  selectorInput: JsonObject;
  selectorRequest: JsonObject;
  startedAt: number;
}

export type ProductionSelectorAdapter = (
  args: ProductionSelectorAdapterArgs,
) => Promise<ProductionSelectorRun>;

export interface ProductionSelectorBackend {
  selectorModel: string;
  contextWindowChars: () => Promise<number>;
  select: ProductionSelectorAdapter;
}

export interface ProductionRoutedInteractionResult {
  routing: {
    selectedModel: string;
    reasoningEffort: string;
    reason: string;
  };
  output: JsonObject;
  prefixHit?: JsonObject;
}

export interface ProductionRoutingExperiment {
  publicEvalCatalog: JsonObject[];
  sourceRoutingStrategy: string | null;
  speculativeRouting: boolean;
  buildRoutingState(args: {
    interaction: ProductionInteractionRequest;
    evals: JsonObject[];
    candidates?: ProductionRoutingCandidate[];
    prefixHits?: JsonObject[];
    previousDecision?: ProductionRoutingPreviousDecision;
  }): Promise<ProductionRoutingState>;
  runRoutedInteraction(args: {
    interaction: ProductionInteractionRequest;
    evals: JsonObject[];
    selectorBackend: ProductionSelectorBackend;
    candidates?: ProductionRoutingCandidate[];
    prefixHits?: JsonObject[];
    previousDecision?: ProductionRoutingPreviousDecision;
  }): Promise<ProductionRoutedInteractionResult>;
}

type RoutedRuntime = {
  loadProductionRoutedRuntimeExperiment: (args: unknown) => Promise<unknown>;
};

export async function loadProductionRoutingExperiment(
  args: {
    routerId: string;
    organizationId: string;
    apiKey?: string;
    // Path to a router resolution captured earlier. Runs the experiment against
    // a fixed router with no control-plane call, which is what makes an offline
    // training run reproducible: the candidate set, pricing, and eval catalog
    // cannot shift underneath it mid-run.
    frozenResolvePath?: string;
    // Digest the resolve was pinned at (run manifest); the loader hashes the
    // bytes it actually parses so a swapped file fails here, not mid-run.
    frozenResolveSha256?: string;
  },
): Promise<ProductionRoutingExperiment> {
  const runtime = await routedRuntime();
  let frozenCredentials: JsonObject | undefined;
  if (args.frozenResolvePath !== undefined) {
    const bytes = await readFile(args.frozenResolvePath);
    if (args.frozenResolveSha256 !== undefined) {
      const digest = createHash("sha256").update(bytes).digest("hex");
      if (digest !== args.frozenResolveSha256) {
        throw new Error(
          `Frozen resolve ${args.frozenResolvePath} does not match its pinned ` +
            `sha256 (expected ${args.frozenResolveSha256}, got ${digest})`,
        );
      }
    }
    frozenCredentials = await withEnvironmentProviderKeys(
      JSON.parse(bytes.toString("utf8")) as JsonObject,
    );
  }
  const loaded = record(
    await runtime.loadProductionRoutedRuntimeExperiment({
      routerId: args.routerId,
      organizationId: args.organizationId,
      ...(frozenCredentials === undefined
        ? {
            apiKey: requiredString(
              args.apiKey ?? process.env["DARI_ROUTING_API_KEY"],
              "DARI_ROUTING_API_KEY",
            ),
          }
        : {}),
      ...(frozenCredentials === undefined ? {} : { frozenCredentials }),
    }),
    "production routed runtime experiment",
  );
  const publicEvalCatalog = jsonRecordArray(
    loaded["publicEvalCatalog"],
    "production routing experiment publicEvalCatalog",
  );
  const sourceRoutingStrategy = loaded["sourceRoutingStrategy"];
  if (sourceRoutingStrategy !== undefined && sourceRoutingStrategy !== null && typeof sourceRoutingStrategy !== "string") {
    throw new Error("Production routing experiment sourceRoutingStrategy must be a string or null");
  }
  const buildRoutingState = loaded["buildRoutingState"];
  if (typeof buildRoutingState !== "function") {
    throw new Error("Production routing experiment does not expose buildRoutingState");
  }
  const runRoutedInteraction = loaded["runRoutedInteraction"];
  if (typeof runRoutedInteraction !== "function") {
    throw new Error("Production routing experiment does not expose runRoutedInteraction");
  }
  const speculativeRouting = loaded["speculativeRouting"];
  if (typeof speculativeRouting !== "boolean") {
    throw new Error("Production routing experiment speculativeRouting must be a boolean");
  }
  return {
    publicEvalCatalog,
    sourceRoutingStrategy: sourceRoutingStrategy ?? null,
    speculativeRouting,
    buildRoutingState: async (stateArgs) =>
      productionRoutingState(await buildRoutingState(stateArgs)),
    runRoutedInteraction: async (runtimeArgs) => {
      if (frozenCredentials !== undefined) {
        await refreshCodexProviderKey(frozenCredentials);
      }
      return productionRoutedInteractionResult(await runRoutedInteraction(runtimeArgs));
    },
  };
}

// A frozen resolve is an artifact that gets copied around and committed by
// accident, so archived copies omit or redact provider keys. The run supplies
// them from the environment instead, and fails here rather than as a 401 from
// the provider partway through a trajectory.
const FROZEN_PROVIDER_KEY_ENV: Record<string, string> = {
  openai: "OPENAI_API_KEY",
  anthropic: "ANTHROPIC_API_KEY",
  fireworks: "FIREWORKS_API_KEY",
};

export async function withEnvironmentProviderKeys(credentials: JsonObject): Promise<JsonObject> {
  const enabledModels = credentials["enabled_models"] as string[] | undefined ?? [];
  if (enabledModels.length === 0) {
    throw new Error(
      "Frozen resolve has no enabled_models; refusing to run without validating provider keys",
    );
  }
  const providers = new Set(
    enabledModels.map((model) => {
      const slash = model.indexOf("/");
      if (slash <= 0) {
        // The runtime itself rejects provider-less ids; failing here names the
        // malformed resolve entry instead of surfacing a puzzling missing-key.
        throw new Error(
          `Frozen resolve enabled_models entry "${model}" has no provider prefix`,
        );
      }
      return model.slice(0, slash);
    }),
  );
  const keys: Record<string, string> = {
    ...((credentials["provider_keys"] as Record<string, string> | undefined) ?? {}),
  };
  const codexOpenAI = codexOpenAIProvider(credentials, enabledModels);
  const missing: string[] = [];
  for (const provider of providers) {
    if (provider === "openai" && codexOpenAI) {
      keys[provider] = await getCodexAccessToken();
      continue;
    }
    if (usableProviderKey(keys[provider])) continue;
    const variable = FROZEN_PROVIDER_KEY_ENV[provider];
    const value = variable === undefined ? undefined : process.env[variable];
    if (value === undefined || value.length === 0) {
      missing.push(variable ?? provider);
      continue;
    }
    keys[provider] = value;
  }
  if (missing.length > 0) {
    throw new Error(
      `Frozen resolve needs provider keys from the environment: ${missing.join(", ")}`,
    );
  }
  return { ...credentials, provider_keys: keys };
}

function codexOpenAIProvider(credentials: JsonObject, enabledModels: string[]): boolean {
  const openAIModels = enabledModels.filter((model) => model.startsWith("openai/"));
  if (openAIModels.length === 0) return false;
  const configs = credentials["model_configs"] as Record<string, JsonObject> | undefined;
  const codexModels = openAIModels.filter(
    (model) => configs?.[model]?.["api"] === "openai-codex-responses",
  );
  if (codexModels.length > 0 && codexModels.length !== openAIModels.length) {
    throw new Error(
      "Frozen resolve mixes Codex OAuth and API-key OpenAI models; one provider credential cannot serve both",
    );
  }
  return codexModels.length > 0;
}

async function refreshCodexProviderKey(credentials: JsonObject): Promise<void> {
  const enabledModels = credentials["enabled_models"] as string[] | undefined ?? [];
  if (!codexOpenAIProvider(credentials, enabledModels)) return;
  const keys = credentials["provider_keys"] as Record<string, string> | undefined;
  if (keys === undefined) {
    throw new Error("Frozen Codex resolve lost its hydrated provider_keys");
  }
  // The routed runtime shallow-copies the frozen resolve, so it retains this
  // nested map. Mutating the existing map refreshes the credential seen by
  // provider execution without changing the immutable on-disk artifact.
  keys.openai = await getCodexAccessToken();
}

function usableProviderKey(value: string | undefined): boolean {
  return value !== undefined && value.length > 0 && value !== "<redacted>";
}

async function routedRuntime(): Promise<RoutedRuntime> {
  const loaded = record(await import(ROUTED_RUNTIME_MODULE), "production routed runtime module");
  return {
    loadProductionRoutedRuntimeExperiment: requiredFunction(
      loaded,
      "loadProductionRoutedRuntimeExperiment",
    ),
  };
}

function productionRoutingState(value: unknown): ProductionRoutingState {
  const serialized = JSON.stringify(value);
  if (serialized === undefined) {
    throw new Error("Production routing state is not JSON serializable");
  }
  const parsed = jsonRecord(
    JSON.parse(serialized) as JsonValue,
    "production routing state",
  );
  return {
    routing: jsonRecord(parsed["routing"], "production routing state routing"),
    selectorInput: jsonRecord(
      parsed["selectorInput"],
      "production routing state selectorInput",
    ),
  };
}

function productionRoutedInteractionResult(value: unknown): ProductionRoutedInteractionResult {
  const parsed = jsonRecord(
    JSON.parse(JSON.stringify(value)) as JsonValue,
    "production routed interaction result",
  );
  return {
    routing: routingDecision(parsed["routing"], "production routed interaction result routing"),
    output: jsonRecord(parsed["output"], "production routed interaction result output"),
    ...(parsed["prefixHit"] === undefined
      ? {}
      : {
          prefixHit: jsonRecord(
            parsed["prefixHit"],
            "production routed interaction result prefixHit",
          ),
        }),
  };
}

function routingDecision(value: unknown, label: string): ProductionRoutedInteractionResult["routing"] {
  const record = jsonRecord(value, label);
  return {
    selectedModel: requiredString(record["selectedModel"], `${label}.selectedModel`),
    reasoningEffort: requiredString(record["reasoningEffort"], `${label}.reasoningEffort`),
    reason: requiredString(record["reason"], `${label}.reason`),
  };
}

function requiredFunction<T>(module: Record<string, unknown>, name: string): T {
  const value = module[name];
  if (typeof value !== "function") {
    throw new Error(`Production routing module does not export ${name}`);
  }
  return value as T;
}

function jsonRecordArray(value: unknown, label: string): JsonObject[] {
  if (!Array.isArray(value)) throw new Error(`${label} must be an array`);
  return value.map((entry, index) => jsonRecord(entry, `${label}[${index}]`));
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}
