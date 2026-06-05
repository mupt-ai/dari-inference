#!/usr/bin/env node
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1';
const OPENAI_BASE_URL = 'https://api.openai.com/v1';
const ANTHROPIC_BASE_URL = 'https://api.anthropic.com';
const DEFAULT_PROVIDER = 'openrouter';
const DEFAULT_API = 'openai-completions';
const PROVIDER_KEY_ENV = {
  openrouter: 'OPENROUTER_API_KEY',
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
};

async function main() {
  const input = JSON.parse(await fs.readFile('/dev/stdin', 'utf8'));
  const piAi = await importPiAi();
  const result = await runProviderCall(piAi, input.request, input.settings || {});
  process.stdout.write(JSON.stringify(result));
}

async function importPiAi() {
  const spec = process.env.DARI_PI_AI_IMPORT || '/opt/dari-pi-sdk/node_modules/@earendil-works/pi-ai';
  if (spec.startsWith('/') || spec.startsWith('.')) {
    const resolved = path.resolve(spec);
    const modulePath = require('node:fs').existsSync(path.join(resolved, 'dist', 'index.js')) ? path.join(resolved, 'dist', 'index.js') : resolved;
    return await import(pathToFileURL(modulePath).href);
  }
  return await import(spec);
}

async function runProviderCall(piAi, request, settings) {
  const model = buildModel(piAi, request.model_json || request.modelJson || {});
  const context = await hydrateImageInputs(buildContext(request.context_json || request.contextJson || {}), settings);
  const options = buildOptions(request.options_json || request.optionsJson || {}, settings, model);
  const startedAt = new Date();
  const message = await piAi.complete(model, context, options);
  const endedAt = new Date();
  const cost = buildProviderCost(message, model, startedAt, endedAt, settings);
  const contextOverflow = typeof piAi.isContextOverflow === 'function'
    ? piAi.isContextOverflow(message, model.contextWindow)
    : false;
  if (request.kind === 'compaction') return { kind: 'raw_result', result_json: message, cost_json: cost, context_overflow: contextOverflow };
  return { kind: 'assistant_message', message_json: message, cost_json: cost, context_overflow: contextOverflow };
}

function buildModel(piAi, modelJson) {
  const rawId = requireString(modelJson.id, 'model_json.id');
  const explicitBaseUrl = optionalString(modelJson.baseUrl);
  const provider = optionalString(modelJson.provider) || inferProvider(rawId, explicitBaseUrl);
  const nativeId = nativeModelId(provider, rawId);
  const normalizedNativeId = normalizeNativeModelId(provider, nativeId);
  const registered = resolveRegisteredModel(piAi, provider, rawId, nativeId, normalizedNativeId);
  const resolvedProvider = optionalString(registered?.provider) || provider;
  const id = optionalString(modelJson.idOverride) || registered?.id || normalizedNativeId;
  const api = optionalString(modelJson.api) || registered?.api || defaultApi(resolvedProvider);
  return {
    ...(registered || {}),
    id,
    name: optionalString(modelJson.name) || registered?.name || id,
    api,
    provider: resolvedProvider,
    baseUrl: explicitBaseUrl || registered?.baseUrl || defaultBaseUrl(resolvedProvider),
    reasoning: optionalBoolean(modelJson.reasoning) ?? registered?.reasoning ?? false,
    input: coerceInput(modelJson.input) || registered?.input || ['text'],
    cost: coerceCost(modelJson.cost) || registered?.cost || { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: optionalNumber(modelJson.contextWindow) || registered?.contextWindow || 128000,
    maxTokens: optionalNumber(modelJson.maxTokens) || registered?.maxTokens || 16384,
    headers: coerceStringRecord(modelJson.headers) || registered?.headers,
    compat: modelJson.compat ?? registered?.compat,
    dariRequestModelId: optionalString(modelJson.dariRequestModelId),
  };
}

function buildContext(contextJson) {
  if (!Array.isArray(contextJson.messages)) throw new Error('Expected context_json.messages to be an array.');
  return { systemPrompt: optionalString(contextJson.systemPrompt), messages: contextJson.messages, tools: Array.isArray(contextJson.tools) ? contextJson.tools : undefined };
}

function buildOptions(optionsJson, settings, model) {
  const apiKey = resolveApiKey(settings, model.provider);
  return {
    ...optionsJson,
    apiKey,
    timeoutMs: (settings.timeout_seconds || 1800) * 1000,
    maxRetries: 0,
    onPayload: async (payload) => prepareProviderPayload(payload, model),
  };
}

function prepareProviderPayload(payload, model) {
  return withOpenRouterUsageInclude(removeUnstoredOpenAIResponseItems(payload, model), model);
}

function withOpenRouterUsageInclude(payload, model) {
  if (model.provider !== DEFAULT_PROVIDER && !String(model.baseUrl || '').includes('openrouter.ai')) return payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return payload;
  return { ...payload, usage: { ...((payload.usage && typeof payload.usage === 'object') ? payload.usage : {}), include: true } };
}

function removeUnstoredOpenAIResponseItems(payload, model) {
  if (model.api !== 'openai-responses' && model.api !== 'azure-openai-responses') return payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload) || !Array.isArray(payload.input)) return payload;

  let changed = false;
  const input = [];
  for (const item of payload.input) {
    if (isUnstoredOpenAIReasoningItem(item)) {
      changed = true;
      continue;
    }
    input.push(item);
  }
  return changed ? { ...payload, input } : payload;
}

function isUnstoredOpenAIReasoningItem(item) {
  // pi-ai calls the Responses API with store=false. Reasoning item ids (rs_*)
  // are therefore not persisted server-side, and replaying them in a later turn
  // can fail with: "Item with id 'rs_...' not found". Drop those opaque
  // reasoning items; the visible assistant/tool transcript remains in input.
  return !!(
    item &&
    typeof item === 'object' &&
    !Array.isArray(item) &&
    item.type === 'reasoning' &&
    typeof item.id === 'string' &&
    item.id.startsWith('rs_')
  );
}

async function hydrateImageInputs(context, settings) {
  const root = settings.object_store_filesystem_root;
  const bucketDefault = settings.object_store_bucket;
  const messages = await Promise.all(context.messages.map(async (message) => {
    if (!Array.isArray(message.content)) return message;
    const content = await Promise.all(message.content.map(async (part) => {
      if (!part || typeof part !== 'object' || part.type !== 'image' || typeof part.data === 'string') return part;
      const bucket = optionalString(part.bucket) || bucketDefault;
      const storageKey = optionalString(part.storageKey) || optionalString(part.storage_key);
      if (!root || !bucket || !storageKey || !optionalString(part.mimeType)) return part;
      const filePath = path.resolve(root, bucket, ...storageKey.split('/'));
      const rel = path.relative(root, filePath);
      if (rel === '' || rel.startsWith('..')) throw new Error('Invalid provider object-store path.');
      return { ...part, data: (await fs.readFile(filePath)).toString('base64') };
    }));
    return { ...message, content };
  }));
  return { ...context, messages };
}

function buildProviderCost(message, model, startedAt, endedAt, settings) {
  const usage = message?.usage; const cost = usage?.cost;
  if (!usage || !cost || typeof cost.total !== 'number') return null;
  const provider = normalizeCostProvider(model.provider);
  return {
    provider,
    model: qualifyModelId(provider, optionalString(model.dariRequestModelId) || optionalString(message.model) || model.id),
    input_tokens: optionalInteger(usage.input) || 0,
    cached_input_tokens: optionalInteger(usage.cacheRead) || 0,
    reasoning_tokens: 0,
    output_tokens: optionalInteger(usage.output) || 0,
    total_cost_usd: String(cost.total),
    started_at: startedAt.toISOString(), ended_at: endedAt.toISOString(),
    provider_request_id: optionalString(message.responseId) || null,
    input_cost_usd: optionalCostString(cost.input), cached_input_cost_usd: optionalCostString(cost.cacheRead),
    reasoning_cost_usd: '0', output_cost_usd: optionalCostString(cost.output),
    metadata_json: { api: optionalString(message.api), provider: optionalString(message.provider) || model.provider },
    managed: settings.llm_api_key_managed !== false,
  };
}

function inferProvider(modelId, explicitBaseUrl) {
  if (explicitBaseUrl) return DEFAULT_PROVIDER;
  if (modelId.startsWith('openai/')) return 'openai';
  if (modelId.startsWith('anthropic/')) return 'anthropic';
  return DEFAULT_PROVIDER;
}

function nativeModelId(provider, modelId) {
  const prefix = `${provider}/`;
  return isDirectProvider(provider) && modelId.startsWith(prefix) ? modelId.slice(prefix.length) : modelId;
}

function normalizeNativeModelId(provider, modelId) {
  if (provider !== 'anthropic') return modelId;
  return modelId.replace(/(?<=\d)\.(?=\d)/g, '-');
}

function resolveRegisteredModel(piAi, provider, rawId, nativeId, normalizedNativeId) {
  if (!piAi.getModel) return undefined;
  return (
    piAi.getModel(provider, nativeId)
    || (normalizedNativeId === nativeId ? undefined : piAi.getModel(provider, normalizedNativeId))
    || piAi.getModel(provider, rawId)
    || (isDirectProvider(provider) ? undefined : piAi.getModel(DEFAULT_PROVIDER, rawId))
  );
}

function isDirectProvider(provider) {
  return provider === 'openai' || provider === 'anthropic';
}

function defaultApi(provider) {
  if (provider === 'openai') return 'openai-responses';
  if (provider === 'anthropic') return 'anthropic-messages';
  return DEFAULT_API;
}

function defaultBaseUrl(provider) {
  if (provider === 'openai') return OPENAI_BASE_URL;
  if (provider === 'anthropic') return ANTHROPIC_BASE_URL;
  return OPENROUTER_BASE_URL;
}

function resolveApiKey(settings, provider) {
  const keyEnv = PROVIDER_KEY_ENV[provider] || PROVIDER_KEY_ENV.openrouter;
  const suppliedApiKey = stripOrNone(settings.llm_api_key);
  const suppliedName = normalizeCredentialName(settings.llm_api_key_name);
  const managed = settings.llm_api_key_managed !== false;

  if (suppliedApiKey && managed && suppliedName && suppliedName !== keyEnv) {
    throw new Error(`${keyEnv} is required for LLM provider execution; managed ${suppliedName} was resolved but the model uses ${provider}.`);
  }
  if (suppliedApiKey) return suppliedApiKey;

  const providerEnvApiKey = stripOrNone(process.env[keyEnv]);
  if (providerEnvApiKey) return providerEnvApiKey;

  throw new Error(`${keyEnv} is required for LLM provider execution.`);
}

function normalizeCostProvider(provider) {
  return provider === 'openai' || provider === 'anthropic' ? provider : 'openrouter';
}

function qualifyModelId(provider, modelId) {
  if ((provider === 'openai' || provider === 'anthropic') && !modelId.startsWith(`${provider}/`)) return `${provider}/${modelId}`;
  return modelId;
}

function requireString(value, label) { if (typeof value === 'string' && value) return value; throw new Error(`Expected non-empty string ${label}.`); }
function optionalString(value) { return typeof value === 'string' && value ? value : undefined; }
function stripOrNone(value) { if (typeof value !== 'string') return undefined; const trimmed = value.trim(); return trimmed ? trimmed : undefined; }
function normalizeCredentialName(value) { const trimmed = stripOrNone(value); return trimmed ? trimmed.toUpperCase() : undefined; }
function optionalBoolean(value) { return typeof value === 'boolean' ? value : undefined; }
function optionalNumber(value) { return typeof value === 'number' && Number.isFinite(value) ? value : undefined; }
function optionalInteger(value) { return Number.isInteger(value) ? value : undefined; }
function optionalCostString(value) { return typeof value === 'number' && Number.isFinite(value) ? String(value) : null; }
function coerceInput(value) { if (!Array.isArray(value)) return undefined; const input = value.filter(v => v === 'text' || v === 'image'); return input.length ? input : undefined; }
function coerceCost(value) { if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined; return { input: optionalNumber(value.input) || 0, output: optionalNumber(value.output) || 0, cacheRead: optionalNumber(value.cacheRead) || 0, cacheWrite: optionalNumber(value.cacheWrite) || 0 }; }
function coerceStringRecord(value) { if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined; const out = {}; for (const [k, v] of Object.entries(value)) if (typeof v === 'string') out[k] = v; return Object.keys(out).length ? out : undefined; }

main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
