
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
    // A router resolution captured earlier. Runs the experiment against a fixed
    // router with no control-plane call, which is what makes an offline
    // training run reproducible: the candidate set, pricing, and eval catalog
    // cannot shift underneath it mid-run.
    frozenResolve?: JsonObject;
    // Impute missing eval scores as production does, calibrated against the
    // resolve's public eval catalog.
    evalScoreImputation: boolean;
  },
): Promise<ProductionRoutingExperiment> {
  const runtime = await routedRuntime();
  let frozenCredentials: JsonObject | undefined;
  if (args.frozenResolve !== undefined) {
    frozenCredentials = await withEnvironmentProviderKeys(args.frozenResolve);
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
      evalScoreImputation: args.evalScoreImputation,
    }),
    "production routed runtime experiment",
  );
  const buildRoutingState = loaded["buildRoutingState"];
  if (typeof buildRoutingState !== "function") {
    throw new Error("Production routing experiment does not expose buildRoutingState");
  }
  const runRoutedInteraction = loaded["runRoutedInteraction"];
  if (typeof runRoutedInteraction !== "function") {
    throw new Error("Production routing experiment does not expose runRoutedInteraction");
  }
  return {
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
// the provider partway through a trajectory. Keys are looked up by the
// provider that serves each model (its model config's provider), as the
// runtime does, not by the model id's owner namespace.
const FROZEN_PROVIDER_KEY_ENV: Record<string, string> = {
  openai: "OPENAI_API_KEY",
  anthropic: "ANTHROPIC_API_KEY",
  fireworks: "FIREWORKS_API_KEY",
  "vercel-ai-gateway": "AI_GATEWAY_API_KEY",
};

export async function withEnvironmentProviderKeys(credentials: JsonObject): Promise<JsonObject> {
  const enabledModels = credentials["enabled_models"] as string[] | undefined ?? [];
  if (enabledModels.length === 0) {
    throw new Error(
      "Frozen resolve has no enabled_models; refusing to run without validating provider keys",
    );
  }
  const providers = new Set(enabledModels.map((model) => servingProvider(credentials, model)));
  const keys: Record<string, string> = {
    ...((credentials["provider_keys"] as Record<string, string> | undefined) ?? {}),
  };
  const codexProvider = codexOpenAIProvider(credentials, enabledModels);
  const missing: string[] = [];
  for (const provider of providers) {
    if (provider === codexProvider) {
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

function servingProvider(credentials: JsonObject, model: string): string {
  const configs = credentials["model_configs"] as Record<string, JsonObject> | undefined;
  const configured = configs?.[model]?.["provider"];
  if (typeof configured === "string" && configured.length > 0) return configured;
  const slash = model.indexOf("/");
  if (slash <= 0) {
    // The runtime itself rejects provider-less ids; failing here names the
    // malformed resolve entry instead of surfacing a puzzling missing-key.
    throw new Error(`Frozen resolve enabled_models entry "${model}" has no provider prefix`);
  }
  return model.slice(0, slash);
}

// The provider serving the resolve's OpenAI models through Codex OAuth, if they are.
function codexOpenAIProvider(credentials: JsonObject, enabledModels: string[]): string | undefined {
  const openAIModels = enabledModels.filter((model) => model.startsWith("openai/"));
  const configs = credentials["model_configs"] as Record<string, JsonObject> | undefined;
  const codexModels = openAIModels.filter(
    (model) => configs?.[model]?.["api"] === "openai-codex-responses",
  );
  if (codexModels.length === 0) return undefined;
  if (codexModels.length !== openAIModels.length) {
    throw new Error(
      "Frozen resolve mixes Codex OAuth and API-key OpenAI models; one provider credential cannot serve both",
    );
  }
  return servingProvider(credentials, codexModels[0]!);
}

async function refreshCodexProviderKey(credentials: JsonObject): Promise<void> {
  const enabledModels = credentials["enabled_models"] as string[] | undefined ?? [];
  const codexProvider = codexOpenAIProvider(credentials, enabledModels);
  if (codexProvider === undefined) return;
  const keys = credentials["provider_keys"] as Record<string, string> | undefined;
  if (keys === undefined) {
    throw new Error("Frozen Codex resolve lost its hydrated provider_keys");
  }
  // The routed runtime shallow-copies the frozen resolve, so it retains this
  // nested map. Mutating the existing map refreshes the credential seen by
  // provider execution without changing the immutable on-disk artifact.
  keys[codexProvider] = await getCodexAccessToken();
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

function record(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}
