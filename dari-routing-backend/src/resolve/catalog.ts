// Type-only, with the connection passed in: Node consumers of the hosted
// platform (dari-training) load this module without the `bun` package.
import type { SQL } from "bun";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { selectCatalogRecords, type CatalogRecord } from "../store/resolve_reads";
import { ResolveConfigError } from "./credentials";

/**
 * The control plane's router model catalog (`routing_model_catalog/`), read
 * side only: the deploy-versioned built-in offerings from
 * `dari-backend/config`, organizations' custom models from
 * `routing_model_catalog_entries`, execution configs, and live gateway
 * prices. Field names match the Python dataclasses.
 */

export const REASONING_EFFORT_VALUES = ["off", "minimal", "low", "medium", "high", "xhigh", "max"] as const;

export type ModelCostTier = {
  input_tokens_above: number;
  input: number;
  output: number;
  cached_input: number | null;
  cache_write: number | null;
};

export type ModelCost = {
  input: number;
  output: number;
  cached_input: number | null;
  cache_write: number | null;
  tiers: ModelCostTier[];
};

export type CatalogEntry = {
  id: string;
  provider: string;
  display_name: string;
  cost: ModelCost;
  default_provider: string | null;
  deprecated: boolean;
  provider_label: string | null;
  native_model_id: string | null;
  base_url: string | null;
  credential_id: string | null;
  api: string | null;
  context_window: number | null;
  standard_context_limit: number | null;
  max_output_tokens: number | null;
  supported_thinking_levels: string[] | null;
  default_thinking_level: string | null;
  thinking_level_aliases: Record<string, string> | null;
  average_output_tokens: Record<string, number> | null;
  supports_managed_key: boolean;
  supports_fast_mode: boolean;
  fast_mode_cost: ModelCost | null;
  organization_id: string | null;
};

export type ExecutionConfig = {
  provider: string;
  native_model_id: string;
  api: string;
  base_url: string | null;
  context_window: number | null;
  cost: ModelCost;
  supported_thinking_levels: string[] | null;
  supports_managed_key: boolean;
  standard_context_limit: number | null;
  max_output_tokens: number | null;
  average_output_tokens: Record<string, number> | null;
  default_thinking_level: string | null;
  thinking_level_aliases: Record<string, string> | null;
  credential_id: string | null;
  fast_mode: boolean;
  supports_fast_mode: boolean;
  fast_mode_cost: ModelCost | null;
};

export type CanonicalModel = {
  id: string;
  display_name: string;
  default_provider: string;
  deprecated: boolean;
  average_output_tokens: Record<string, number> | null;
};

// Providers (providers.py) and gateways (gateways.py).

type ProviderDefaults = { label: string; base_url: string | null; api: string; endpoint_from_credential?: boolean };

const PROVIDER_DEFAULTS: ReadonlyMap<string, ProviderDefaults> = new Map([
  ["openai", { label: "OpenAI", base_url: "https://api.openai.com/v1", api: "openai-responses" }],
  ["anthropic", { label: "Anthropic", base_url: "https://api.anthropic.com", api: "anthropic-messages" }],
  ["fireworks", { label: "Fireworks", base_url: "https://api.fireworks.ai/inference/v1", api: "openai-completions" }],
  ["meta", { label: "Meta", base_url: null, api: "openai-responses" }],
  ["xai", { label: "xAI", base_url: "https://api.x.ai/v1", api: "openai-responses" }],
  ["opencode-go", { label: "OpenCode Go", base_url: "https://opencode.ai/inference/go/openai/v1", api: "openai-completions" }],
  ["github-copilot", { label: "GitHub Copilot", base_url: "https://api.individual.githubcopilot.com", api: "openai-responses" }],
  ["vercel-token-pass", { label: "Vercel Token Pass", base_url: "https://ai-gateway.vercel.sh", api: "anthropic-messages" }],
  ["google", { label: "Google", base_url: "https://generativelanguage.googleapis.com/v1beta", api: "google-generative-ai" }],
  ["amazon-bedrock", { label: "Amazon Bedrock", base_url: "https://bedrock-runtime.us-east-1.amazonaws.com", api: "bedrock-converse-stream" }],
  ["azure", { label: "Microsoft Azure", base_url: null, api: "azure-openai-responses", endpoint_from_credential: true }],
]);

export type Gateway = {
  slug: string;
  label: string;
  base_url: string;
  api: string;
  models_url: string;
  input_key: string;
  output_key: string;
};

export const GATEWAYS: ReadonlyMap<string, Gateway> = new Map([
  ["openrouter", {
    slug: "openrouter",
    label: "OpenRouter",
    base_url: "https://openrouter.ai/api/v1",
    api: "openai-completions",
    models_url: "https://openrouter.ai/api/v1/models",
    input_key: "prompt",
    output_key: "completion",
  }],
  ["vercel-ai-gateway", {
    slug: "vercel-ai-gateway",
    label: "Vercel AI Gateway",
    base_url: "https://ai-gateway.vercel.sh/v1",
    api: "openai-completions",
    models_url: "https://ai-gateway.vercel.sh/v1/models",
    input_key: "input",
    output_key: "output",
  }],
]);

const PROVIDER_PATTERN = /^[a-z][a-z0-9_.-]{0,119}$/;

function builtin(provider: string): ProviderDefaults | Gateway | undefined {
  const normalized = provider.trim().toLowerCase();
  return PROVIDER_DEFAULTS.get(normalized) ?? GATEWAYS.get(normalized);
}

export function providerLabel(provider: string): string {
  const normalized = provider.trim().toLowerCase();
  const defaults = builtin(normalized);
  if (defaults !== undefined) return defaults.label;
  const parts = normalized.split(/[-_.]+/).filter(Boolean);
  return parts.map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase()).join(" ") || normalized;
}

export function normalizeProviderName(provider: string): string {
  const name = provider.trim().toLowerCase();
  if (!PROVIDER_PATTERN.test(name)) {
    throw new ResolveConfigError(
      "Routing provider must start with a lowercase letter and contain only lowercase letters, numbers, '.', '_', or '-'.",
    );
  }
  return name;
}

export function endpointFromCredential(provider: string): boolean {
  return PROVIDER_DEFAULTS.get(provider.trim().toLowerCase())?.endpoint_from_credential === true;
}

function defaultApi(provider: string): string {
  return builtin(provider)?.api ?? "openai-completions";
}

function defaultBaseUrl(provider: string): string | null {
  return builtin(provider)?.base_url ?? null;
}

export function providerForModel(model: string): string {
  const normalized = model.trim();
  const canonical = canonicalModels().find((candidate) => candidate.id === normalized);
  if (canonical !== undefined) return normalizeProviderName(canonical.default_provider);
  const slash = normalized.indexOf("/");
  if (slash <= 0) throw new ResolveConfigError(`Unsupported routing model ${JSON.stringify(model)}.`);
  const provider = normalized.slice(0, slash).toLowerCase();
  if (!PROVIDER_PATTERN.test(provider)) {
    throw new ResolveConfigError(
      "model provider must start with a lowercase letter and contain only lowercase letters, numbers, '.', '_', or '-'.",
    );
  }
  return provider;
}

// Loading (loader.py) with the value transforms of validation.py.

type RawCost = {
  input: number;
  output: number;
  cached_input?: number | null;
  cache_write?: number | null;
  tiers?: Array<{ input_tokens_above: number; input: number; output: number; cached_input?: number | null; cache_write?: number | null }>;
};

type RawMapping = {
  model_id: string;
  native_model_id: string;
  context_window?: number | null;
  standard_context_limit?: number | null;
  max_output_tokens?: number | null;
  supported_thinking_levels?: string[] | null;
  default_thinking_level?: string | null;
  thinking_level_aliases?: Record<string, string> | null;
  cost: RawCost;
  provider?: string;
  provider_label?: string | null;
  base_url?: string | null;
  api?: string | null;
  supports_managed_key?: boolean;
  supports_fast_mode?: boolean;
  fast_mode_cost?: RawCost | null;
  gateway?: string;
};

function configDirectory(): string {
  let directory = dirname(fileURLToPath(import.meta.url));
  for (;;) {
    const candidate = join(directory, "dari-backend", "config");
    if (existsSync(join(candidate, "router-model-catalog.json"))) return candidate;
    const parent = dirname(directory);
    if (parent === directory) throw new Error("Could not locate the router model configuration directory.");
    directory = parent;
  }
}

function readConfig<T>(name: string): T {
  return JSON.parse(readFileSync(join(configDirectory(), name), "utf8")) as T;
}

function cost(raw: RawCost): ModelCost {
  return {
    input: Number(raw.input),
    output: Number(raw.output),
    cached_input: raw.cached_input ?? null,
    cache_write: raw.cache_write ?? null,
    tiers: (raw.tiers ?? []).map((tier) => ({
      input_tokens_above: tier.input_tokens_above,
      input: tier.input,
      output: tier.output,
      cached_input: tier.cached_input ?? null,
      cache_write: tier.cache_write ?? null,
    })),
  };
}

function optionalString(value: string | null | undefined): string | null {
  if (value === null || value === undefined) return null;
  return value.trim() || null;
}

function thinkingLevels(value: readonly string[] | null | undefined): string[] | null {
  if (value === null || value === undefined) return null;
  const levels: string[] = [];
  for (const item of value) {
    const level = item.trim().toLowerCase();
    if (!levels.includes(level)) levels.push(level);
  }
  return levels;
}

function lowerKeys<T>(value: Record<string, T> | null | undefined, mapValue: (v: T) => T = (v) => v): Record<string, T> | null {
  if (value === null || value === undefined) return null;
  return Object.fromEntries(Object.entries(value).map(([key, v]) => [key.trim().toLowerCase(), mapValue(v)]));
}

function baseUrl(value: string | null | undefined): string | null {
  const normalized = optionalString(value);
  return normalized === null ? null : normalized.replace(/\/+$/, "");
}

let canonical: CanonicalModel[] | undefined;
let offerings: CatalogEntry[] | undefined;
let defaults: CatalogEntry[] | undefined;

export function canonicalModels(): CanonicalModel[] {
  canonical ??= readConfig<{ models: Array<Partial<CanonicalModel> & { id: string; display_name: string; default_provider: string }> }>(
    "router-model-catalog.json",
  ).models.map((model) => ({
    id: model.id,
    display_name: model.display_name,
    default_provider: model.default_provider,
    deprecated: model.deprecated ?? false,
    average_output_tokens: model.average_output_tokens ?? null,
  }));
  return canonical;
}

/** Every deploy-versioned built-in model offering: provider mappings, then gateway mappings. */
export function builtInOfferings(): CatalogEntry[] {
  if (offerings !== undefined) return offerings;
  const models = new Map(canonicalModels().map((model) => [model.id, model]));
  const entries: CatalogEntry[] = [];
  const offering = (
    mapping: RawMapping,
    provider: string,
    label: string | null,
    extra: Pick<CatalogEntry, "base_url" | "api" | "supports_managed_key" | "supports_fast_mode" | "fast_mode_cost">,
  ): CatalogEntry => {
    const model = models.get(mapping.model_id);
    if (model === undefined) throw new Error(`Mapping references unknown router model ${JSON.stringify(mapping.model_id)}.`);
    return {
      id: model.id.trim(),
      provider,
      display_name: model.display_name.trim(),
      cost: cost(mapping.cost),
      default_provider: model.default_provider,
      deprecated: model.deprecated,
      provider_label: optionalString(label) ?? providerLabel(provider),
      native_model_id: optionalString(mapping.native_model_id),
      base_url: baseUrl(extra.base_url),
      credential_id: null,
      api: optionalString(extra.api),
      context_window: mapping.context_window ?? null,
      standard_context_limit: mapping.standard_context_limit ?? null,
      max_output_tokens: mapping.max_output_tokens ?? null,
      supported_thinking_levels: thinkingLevels(mapping.supported_thinking_levels),
      default_thinking_level: mapping.default_thinking_level?.trim().toLowerCase() ?? null,
      thinking_level_aliases: lowerKeys(mapping.thinking_level_aliases, (v) => v.trim().toLowerCase()),
      average_output_tokens: lowerKeys(model.average_output_tokens),
      supports_managed_key: extra.supports_managed_key,
      supports_fast_mode: extra.supports_fast_mode,
      fast_mode_cost: extra.fast_mode_cost,
      organization_id: null,
    };
  };
  for (const mapping of readConfig<{ provider_model_mappings: RawMapping[] }>("provider-model-mappings.json").provider_model_mappings) {
    const provider = normalizeProviderName(mapping.provider!);
    if (GATEWAYS.has(provider)) throw new Error(`Gateway ${provider} offerings belong in the gateway model mappings.`);
    entries.push(offering(mapping, provider, mapping.provider_label ?? null, {
      base_url: mapping.base_url ?? null,
      api: mapping.api ?? null,
      supports_managed_key: mapping.supports_managed_key ?? true,
      supports_fast_mode: mapping.supports_fast_mode ?? false,
      fast_mode_cost: mapping.fast_mode_cost ? cost(mapping.fast_mode_cost) : null,
    }));
  }
  for (const mapping of readConfig<{ gateway_model_mappings: RawMapping[] }>("gateway-model-mappings.json").gateway_model_mappings) {
    const gateway = GATEWAYS.get(normalizeProviderName(mapping.gateway!));
    if (gateway === undefined) throw new Error(`Gateway mapping references unknown gateway ${mapping.gateway}.`);
    entries.push(offering(mapping, gateway.slug, gateway.label, {
      base_url: null,
      api: null,
      supports_managed_key: false,
      supports_fast_mode: false,
      fast_mode_cost: null,
    }));
  }
  offerings = entries;
  return offerings;
}

/** Each canonical model's default-provider offering. */
export function builtInCatalogEntries(): CatalogEntry[] {
  if (defaults !== undefined) return defaults;
  const defaultProviders = new Map(canonicalModels().map((model) => [model.id, model.default_provider]));
  defaults = builtInOfferings().filter((entry) => defaultProviders.get(entry.id) === entry.provider);
  return defaults;
}

// Execution configs (execution.py, queries.py, persistence.py).

export function executionConfigFromEntry(entry: CatalogEntry): ExecutionConfig {
  if (!entry.native_model_id) throw new ResolveConfigError(`Router model ${JSON.stringify(entry.id)} is missing native_model_id.`);
  return {
    provider: entry.provider,
    native_model_id: entry.native_model_id,
    api: entry.api || defaultApi(entry.provider),
    base_url: entry.base_url || defaultBaseUrl(entry.provider),
    context_window: entry.context_window,
    standard_context_limit: entry.standard_context_limit,
    max_output_tokens: entry.max_output_tokens,
    cost: entry.cost,
    supported_thinking_levels: entry.supported_thinking_levels,
    average_output_tokens: entry.average_output_tokens,
    default_thinking_level: entry.default_thinking_level,
    thinking_level_aliases: entry.thinking_level_aliases,
    supports_managed_key: entry.supports_managed_key,
    credential_id: entry.credential_id,
    fast_mode: false,
    supports_fast_mode: entry.supports_fast_mode,
    fast_mode_cost: entry.fast_mode_cost,
  };
}

function entryFromRecord(record: CatalogRecord): CatalogEntry {
  const levels = typeof record.supported_thinking_levels === "string"
    ? JSON.parse(record.supported_thinking_levels)
    : record.supported_thinking_levels;
  const number = (value: number | string | null) => (value === null ? null : Number(value));
  return {
    id: record.id,
    provider: record.provider,
    provider_label: record.provider_label,
    display_name: record.display_name,
    native_model_id: record.native_model_id,
    base_url: record.base_url,
    credential_id: record.credential_id,
    api: record.api,
    context_window: record.context_window,
    supported_thinking_levels: thinkingLevels(levels as string[] | null),
    supports_managed_key: record.supports_managed_key,
    organization_id: record.organization_id,
    cost: {
      input: Number(record.input_cost_per_mtok),
      output: Number(record.output_cost_per_mtok),
      cached_input: number(record.cached_input_cost_per_mtok),
      cache_write: number(record.cache_write_cost_per_mtok),
      tiers: [],
    },
    default_provider: null,
    deprecated: false,
    standard_context_limit: null,
    max_output_tokens: null,
    default_thinking_level: null,
    thinking_level_aliases: null,
    average_output_tokens: null,
    supports_fast_mode: false,
    fast_mode_cost: null,
  };
}

/** `normalize_model_provider_bindings` with `ignore_unavailable_bindings=True`. */
async function modelProviderBindings(
  sql: SQL,
  models: readonly string[],
  organizationId: string | null,
  modelProviders: Record<string, string> | null,
): Promise<Map<string, string>> {
  const normalizedModels = [...new Set(models.map((model) => model.trim()))];
  const configured = modelProviders ?? {};
  if (modelProviders !== null) {
    const keys = new Set(Object.keys(configured));
    if (keys.size !== normalizedModels.length || normalizedModels.some((model) => !keys.has(model))) {
      throw new ResolveConfigError("Model providers must contain exactly the router's enabled models.");
    }
  }
  const builtInDefaults = new Map(canonicalModels().map((model) => [model.id, normalizeProviderName(model.default_provider)]));
  const customRecords = organizationId !== null
    ? await selectCatalogRecords(sql, normalizedModels.filter((model) => !builtInDefaults.has(model)), organizationId)
    : new Map<string, CatalogRecord>();
  const available = new Set(builtInOfferings().map((entry) => `${entry.id}\u0000${entry.provider}`));
  const bindings = new Map<string, string>();
  for (const modelId of normalizedModels) {
    const customRecord = customRecords.get(modelId);
    // Python evaluates `provider_for_model` as the `.get` default eagerly.
    const fallback = customRecord === undefined ? providerForModel(modelId) : null;
    const defaultProvider = customRecord !== undefined
      ? normalizeProviderName(customRecord.provider)
      : builtInDefaults.get(modelId) ?? fallback!;
    const provider = normalizeProviderName(configured[modelId] || defaultProvider);
    if (customRecord !== undefined) {
      if (provider !== defaultProvider) {
        throw new ResolveConfigError(
          `Custom router model ${JSON.stringify(modelId)} is only available through ${providerLabel(defaultProvider)}.`,
        );
      }
    } else if (builtInDefaults.has(modelId) && !available.has(`${modelId}\u0000${provider}`)) {
      continue;
    }
    bindings.set(modelId, provider);
  }
  return bindings;
}

/**
 * `router_model_execution_configs` without the live gateway price overlay,
 * which makes network calls: apply `withLiveGatewayPrices` after releasing
 * the connection.
 */
export async function routerModelExecutionConfigs(
  sql: SQL,
  models: string[],
  opts: { organizationId: string | null; modelProviders: Record<string, string> | null },
): Promise<Record<string, ExecutionConfig>> {
  const normalized = [...new Set(models.map((model) => model.trim()).filter(Boolean))];
  if (normalized.length === 0) return {};
  const requested = new Set(normalized);
  const selected = await modelProviderBindings(sql, normalized, opts.organizationId, opts.modelProviders);
  const configs: Record<string, ExecutionConfig> = {};
  for (const entry of builtInOfferings()) {
    if (requested.has(entry.id) && selected.get(entry.id) === entry.provider) {
      configs[entry.id] = executionConfigFromEntry(entry);
    }
  }
  const builtInIds = new Set(canonicalModels().map((model) => model.id));
  const legacy = await selectCatalogRecords(
    sql,
    normalized.filter((model) => !(model in configs) && !builtInIds.has(model)),
    null,
  );
  for (const record of legacy.values()) configs[record.id] = executionConfigFromEntry(entryFromRecord(record));
  if (opts.organizationId !== null) {
    const records = await selectCatalogRecords(sql, normalized, opts.organizationId);
    for (const record of records.values()) configs[record.id] = executionConfigFromEntry(entryFromRecord(record));
  }
  return configs;
}

/** Model -> each of `providers` with a built-in offering of it -> its execution config, in `providers` order. */
export function modelOfferingExecutionConfigs(
  models: readonly string[],
  providers: readonly string[],
): Map<string, Map<string, ExecutionConfig>> {
  const requested = new Set(models);
  const byKey = new Map<string, CatalogEntry>();
  for (const entry of builtInOfferings()) {
    if (requested.has(entry.id)) byKey.set(`${entry.id}\u0000${entry.provider}`, entry);
  }
  const configs = new Map<string, Map<string, ExecutionConfig>>();
  for (const model of new Set(models)) {
    for (const provider of providers) {
      const entry = byKey.get(`${model}\u0000${provider}`);
      if (entry === undefined) continue;
      let offered = configs.get(model);
      if (offered === undefined) configs.set(model, (offered = new Map()));
      offered.set(provider, executionConfigFromEntry(entry));
    }
  }
  return configs;
}

// Thinking levels (types.py).

export function normalizeRouterModelThinkingLevel(
  level: string | null,
  modelId: string | null,
  configs: Readonly<Record<string, ExecutionConfig>>,
): string | null {
  if (level === null || modelId === null) return level;
  const aliases = Object.hasOwn(configs, modelId) ? configs[modelId]!.thinking_level_aliases : null;
  return aliases !== null ? (Object.hasOwn(aliases, level) ? aliases[level]! : level) : level;
}

export function thinkingLevelAliasRank(level: string | null, normalized: string | null): [number, number] {
  if (level === null || normalized === null || level === normalized) return [0, 0];
  const position = (effort: string) => (REASONING_EFFORT_VALUES as readonly string[]).indexOf(effort);
  return [1, Math.abs(position(level) - position(normalized))];
}

// Live gateway prices (gateway_prices.py, gateways.py).

const REFRESH_MS = 900_000;
const FETCH_TIMEOUT_MS = 5_000;
const CACHED_INPUT_KEY = "input_cache_read";
const CACHE_WRITE_KEY = "input_cache_write";

type Rates = Record<string, unknown>;

const DECIMAL = /^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i;

/** USD per token to USD per million tokens, rounded once like Python's `float(Decimal(str(v)) * 10**6)`. */
export function perMtok(value: unknown): number | null {
  if (typeof value === "boolean") return null;
  if (typeof value !== "string" && typeof value !== "number") return null;
  if (typeof value === "number" && !Number.isFinite(value)) return null;
  const text = String(value).trim().replaceAll("_", "");
  const match = DECIMAL.exec(text);
  if (match === null || (match[2] === "" && (match[3] ?? "") === "")) return null;
  const [, sign, whole, fraction = "", exponent = "0"] = match;
  const rate = Number(`${sign}${whole || "0"}.${fraction || "0"}e${Number(exponent) + 6}`);
  if (!Number.isFinite(rate) || rate < 0) return null;
  return rate;
}

function isThreshold(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value > 0;
}

function stated(rates: Rates, key: string, pricing: Rates): unknown {
  const value = rates[key];
  return value === null || value === undefined ? pricing[key] : value;
}

function tier(gateway: Gateway, threshold: number, pricing: Rates, rates: Rates): ModelCostTier | null {
  const input = perMtok(stated(rates, gateway.input_key, pricing));
  const output = perMtok(stated(rates, gateway.output_key, pricing));
  if (!input || !output) return null;
  return {
    input_tokens_above: threshold,
    input,
    output,
    cached_input: perMtok(rates[CACHED_INPUT_KEY]),
    cache_write: perMtok(rates[CACHE_WRITE_KEY]),
  };
}

function contextTiers(gateway: Gateway, pricing: Rates): ModelCostTier[] {
  const tiers: ModelCostTier[] = [];
  if (gateway.slug === "openrouter") {
    const overrides = pricing.overrides ?? [];
    if (!Array.isArray(overrides)) return [];
    for (const override of overrides) {
      if (!isRecord(override)) continue;
      const threshold = override.min_prompt_tokens;
      if (!isThreshold(threshold)) continue;
      if (["utc_days", "utc_start", "utc_end"].some((key) => key in override)) continue;
      const parsed = tier(gateway, threshold, pricing, override);
      if (parsed !== null) tiers.push(parsed);
    }
    return tiers;
  }
  const ranged = new Map<number, Rates>();
  for (const key of [gateway.input_key, gateway.output_key, CACHED_INPUT_KEY, CACHE_WRITE_KEY]) {
    const ranges = pricing[`${key}_tiers`] ?? [];
    if (!Array.isArray(ranges)) continue;
    for (const item of ranges) {
      if (!isRecord(item) || item.cost === null || item.cost === undefined) continue;
      if (isThreshold(item.min)) {
        const rates = ranged.get(item.min - 1) ?? {};
        rates[key] = item.cost;
        ranged.set(item.min - 1, rates);
      }
    }
  }
  for (const threshold of [...ranged.keys()].sort((a, b) => a - b)) {
    const parsed = tier(gateway, threshold, pricing, ranged.get(threshold)!);
    if (parsed !== null) tiers.push(parsed);
  }
  return tiers;
}

/** One models-list `pricing` object; null when unusable. */
export function gatewayModelPrice(gateway: Gateway, pricing: unknown): ModelCost | null {
  if (!isRecord(pricing)) return null;
  const input = perMtok(pricing[gateway.input_key]);
  const output = perMtok(pricing[gateway.output_key]);
  // Zero base rates can be unpublished placeholders, not free inference.
  if (!input || !output) return null;
  return {
    input,
    output,
    cached_input: perMtok(pricing[CACHED_INPUT_KEY]),
    cache_write: perMtok(pricing[CACHE_WRITE_KEY]),
    tiers: contextTiers(gateway, pricing),
  };
}

function isRecord(value: unknown): value is Rates {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export type PriceFeed = { prices(): Promise<ReadonlyMap<string, ModelCost>> };
type Fetcher = (url: string, init: { signal: AbortSignal }) => Promise<Response>;

/**
 * A gateway's public per-model prices: the last successful fetch while the
 * gateway is unreachable, empty before the first success. A failed refresh
 * backs off a full interval.
 */
export class GatewayPriceFeed implements PriceFeed {
  private fetchedAt: number | null = null;
  private refreshing = false;
  private current: ReadonlyMap<string, ModelCost> = new Map();

  constructor(
    private readonly gateway: Gateway,
    private readonly fetcher: Fetcher = (url, init) => fetch(url, init),
    private readonly refreshMs = REFRESH_MS,
  ) {}

  async prices(): Promise<ReadonlyMap<string, ModelCost>> {
    if (this.fresh() || this.refreshing) return this.current;
    this.refreshing = true;
    try {
      this.current = await this.fetchPrices();
    } catch (error) {
      console.warn(`${this.gateway.label} price refresh failed: ${error instanceof Error ? error.message : String(error)}`);
    } finally {
      this.refreshing = false;
      this.fetchedAt = performance.now();
    }
    return this.current;
  }

  private fresh(): boolean {
    return this.fetchedAt !== null && performance.now() - this.fetchedAt < this.refreshMs;
  }

  private async fetchPrices(): Promise<Map<string, ModelCost>> {
    const response = await this.fetcher(this.gateway.models_url, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload: unknown = await response.json();
    const models = isRecord(payload) ? payload.data : undefined;
    if (!Array.isArray(models)) throw new Error(`${this.gateway.label} models response has no data list.`);
    const prices = new Map<string, ModelCost>();
    for (const model of models) {
      if (!isRecord(model)) continue;
      const price = gatewayModelPrice(this.gateway, model.pricing);
      if (typeof model.id === "string" && model.id && price !== null) prices.set(model.id.toLowerCase(), price);
    }
    if (prices.size === 0) throw new Error(`${this.gateway.label} models response contained no usable prices.`);
    return prices;
  }
}

let feeds: ReadonlyMap<string, PriceFeed> | undefined;

function priceFeeds(): ReadonlyMap<string, PriceFeed> {
  feeds ??= new Map([...GATEWAYS].map(([slug, gateway]) => [slug, new GatewayPriceFeed(gateway)]));
  return feeds;
}

/** Replace the process's feeds (null restores the real ones on next use). */
export function setGatewayPriceFeedsForTests(replacement: ReadonlyMap<string, PriceFeed> | null): void {
  feeds = replacement ?? undefined;
}

function overlayTiers(snapshots: ModelCostTier[], live: ModelCostTier[]): ModelCostTier[] {
  const tiers = new Map(snapshots.map((item) => [item.input_tokens_above, item]));
  for (const item of live) {
    const snapshot = tiers.get(item.input_tokens_above);
    tiers.set(item.input_tokens_above, {
      ...item,
      cached_input: item.cached_input || (snapshot?.cached_input ?? null),
      cache_write: item.cache_write || (snapshot?.cache_write ?? null),
    });
  }
  return [...tiers.keys()].sort((a, b) => a - b).map((threshold) => tiers.get(threshold)!);
}

function liveCost(nativeModelId: string | null, snapshot: ModelCost, prices: ReadonlyMap<string, ModelCost> | undefined): ModelCost | null {
  if (!nativeModelId || prices === undefined) return null;
  const price = prices.get(nativeModelId.toLowerCase());
  if (price === undefined) return null;
  // Cache rates override only when the gateway states a positive one.
  return {
    ...snapshot,
    input: price.input,
    output: price.output,
    cached_input: price.cached_input ? price.cached_input : snapshot.cached_input,
    cache_write: price.cache_write ? price.cache_write : snapshot.cache_write,
    tiers: overlayTiers(snapshot.tiers, price.tiers),
  };
}

/** `configs_with_live_gateway_prices`: each gateway model's current price, else its snapshot. */
export async function withLiveGatewayPrices(
  configs: Record<string, ExecutionConfig>,
): Promise<Record<string, ExecutionConfig>> {
  const available = priceFeeds();
  const slugs = [...new Set(Object.values(configs).map((config) => config.provider))]
    .filter((provider) => available.has(provider))
    .sort();
  const fetched = await Promise.all(slugs.map((slug) => available.get(slug)!.prices()));
  const prices = new Map<string, ReadonlyMap<string, ModelCost>>();
  slugs.forEach((slug, index) => {
    if (fetched[index]!.size > 0) prices.set(slug, fetched[index]!);
  });
  if (prices.size === 0) return configs;
  return Object.fromEntries(
    Object.entries(configs).map(([model, config]) => {
      const live = liveCost(config.native_model_id, config.cost, prices.get(config.provider));
      return [model, live === null ? config : { ...config, cost: live }];
    }),
  );
}
