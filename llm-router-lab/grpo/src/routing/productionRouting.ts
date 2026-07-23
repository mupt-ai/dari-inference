import { jsonRecord, requiredString } from "@dari/router-core";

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
  request: JsonObject;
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
    request: JsonObject;
    evals: JsonObject[];
    candidates?: ProductionRoutingCandidate[];
    prefixHits?: JsonObject[];
    previousDecision?: ProductionRoutingPreviousDecision;
  }): Promise<ProductionRoutingState>;
  runRoutedChatCompletion(args: {
    request: JsonObject;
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
  args: { routerId: string; organizationId: string },
): Promise<ProductionRoutingExperiment> {
  const runtime = await routedRuntime();
  const loaded = record(
    await runtime.loadProductionRoutedRuntimeExperiment(args),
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
  const runRoutedChatCompletion = loaded["runRoutedChatCompletion"];
  if (typeof runRoutedChatCompletion !== "function") {
    throw new Error("Production routing experiment does not expose runRoutedChatCompletion");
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
    runRoutedChatCompletion: async (runtimeArgs) =>
      productionRoutedInteractionResult(await runRoutedChatCompletion(runtimeArgs)),
  };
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
