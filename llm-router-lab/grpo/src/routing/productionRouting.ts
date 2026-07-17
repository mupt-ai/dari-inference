import type { JsonObject, JsonValue } from "../types.js";

const ROUTING_STATE_MODULE: string = "@dari/routing-backend/routing-state";

export type ProductionRouterIdentity =
  | { apiKey: string; organizationId?: never }
  | { organizationId: string; apiKey?: never };

export interface ProductionRoutingState {
  routing: JsonObject;
  selectorInput: JsonObject;
  selectorSystemPrompt: string;
}

export interface ProductionRoutingCandidate extends JsonObject {
  model: string;
  reasoningEffort: string;
}

export interface ProductionRoutingPreviousDecision extends ProductionRoutingCandidate {
  reason: string;
}

export interface ProductionRoutingExperiment {
  publicEvalCatalog: JsonObject[];
  sourceRoutingStrategy: string | null;
  buildRoutingState(args: {
    request: JsonObject;
    evals: JsonObject[];
    candidates?: ProductionRoutingCandidate[];
    prefixHits?: JsonObject[];
    previousDecision?: ProductionRoutingPreviousDecision;
  }): Promise<ProductionRoutingState>;
}

type RoutingStateRuntime = {
  loadProductionRoutingExperiment: (args: unknown) => Promise<unknown>;
  buildProductionRoutingState: (args: unknown) => Promise<unknown>;
};

export async function loadProductionRoutingExperiment(
  args: { routerId: string } & ProductionRouterIdentity,
): Promise<ProductionRoutingExperiment> {
  const runtime = await productionRuntime();
  const loaded = record(
    await runtime.loadProductionRoutingExperiment(args),
    "production routing experiment",
  );
  const publicEvalCatalog = jsonObjectArray(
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
  return {
    publicEvalCatalog,
    sourceRoutingStrategy: sourceRoutingStrategy ?? null,
    buildRoutingState: async (stateArgs) =>
      productionRoutingState(await buildRoutingState(stateArgs)),
  };
}

export async function buildProductionRoutingState(args: {
  routerId: string;
  request: JsonObject;
  credentials: JsonObject;
  evals?: JsonObject[];
}): Promise<ProductionRoutingState> {
  const runtime = await productionRuntime();
  return productionRoutingState(await runtime.buildProductionRoutingState(args));
}

async function productionRuntime(): Promise<RoutingStateRuntime> {
  const loaded = record(await import(ROUTING_STATE_MODULE), "production routing module");
  return {
    loadProductionRoutingExperiment: requiredFunction(
      loaded,
      "loadProductionRoutingExperiment",
    ),
    buildProductionRoutingState: requiredFunction(loaded, "buildProductionRoutingState"),
  };
}

function productionRoutingState(value: unknown): ProductionRoutingState {
  const serialized = JSON.stringify(value);
  if (serialized === undefined) {
    throw new Error("Production routing state is not JSON serializable");
  }
  const parsed = jsonObject(
    JSON.parse(serialized) as JsonValue,
    "production routing state",
  );
  const selectorSystemPrompt = parsed["selectorSystemPrompt"];
  if (typeof selectorSystemPrompt !== "string") {
    throw new Error("Production routing state selectorSystemPrompt must be a string");
  }
  return {
    routing: jsonObject(parsed["routing"], "production routing state routing"),
    selectorInput: jsonObject(
      parsed["selectorInput"],
      "production routing state selectorInput",
    ),
    selectorSystemPrompt,
  };
}

function requiredFunction<T>(module: Record<string, unknown>, name: string): T {
  const value = module[name];
  if (typeof value !== "function") {
    throw new Error(`Production routing module does not export ${name}`);
  }
  return value as T;
}

function jsonObjectArray(value: unknown, label: string): JsonObject[] {
  if (!Array.isArray(value)) throw new Error(`${label} must be an array`);
  return value.map((entry, index) => jsonObject(entry, `${label}[${index}]`));
}

function jsonObject(value: unknown, label: string): JsonObject {
  return record(value, label) as JsonObject;
}

function record(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${label} must be an object`);
  }
  return value as Record<string, unknown>;
}
