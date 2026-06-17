#!/usr/bin/env node
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const BASETEN_BASE_URL = 'https://inference.baseten.co/v1';
const OPENAI_BASE_URL = 'https://api.openai.com/v1';
const ANTHROPIC_BASE_URL = 'https://api.anthropic.com';
const DEFAULT_PROVIDER = 'baseten';
const DEFAULT_API = 'openai-completions';
const PROVIDER_KEY_ENV = {
  baseten: 'BASETEN_API_KEY',
  openai: 'OPENAI_API_KEY',
  anthropic: 'ANTHROPIC_API_KEY',
};
const BASETEN_MODEL_METADATA = {
  'deepseek-ai/DeepSeek-V4-Pro': basetenModel('deepseek-ai/DeepSeek-V4-Pro', 'DeepSeek V4 Pro', 1.74, 3.48, 0.145, 131000, ['text']),
  'zai-org/GLM-5.2': basetenModel('zai-org/GLM-5.2', 'GLM 5.2', 1.5, 4.5, 0.3, 131000, ['text']),
  'zai-org/GLM-5.1': basetenModel('zai-org/GLM-5.1', 'GLM 5.1', 1.3, 4.3, 0.26, 202000, ['text']),
  'moonshotai/Kimi-K2.7-Code': basetenModel('moonshotai/Kimi-K2.7-Code', 'Kimi K2.7 Code', 0.95, 4, 0.16, 262000, ['text']),
  'moonshotai/Kimi-K2.6': basetenModel('moonshotai/Kimi-K2.6', 'Kimi K2.6', 0.95, 4, 0.16, 262000, ['text', 'image']),
  'nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B': basetenModel(
    'nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B',
    'Nemotron Ultra',
    0.6,
    2.4,
    0.12,
    202000,
    ['text'],
  ),
  'nvidia/Nemotron-120B-A12B': basetenModel('nvidia/Nemotron-120B-A12B', 'Nemotron Super', 0.3, 0.75, 0.06, 202000, ['text']),
  'openai/gpt-oss-120b': basetenModel('openai/gpt-oss-120b', 'OpenAI GPT OSS 120B', 0.1, 0.5, 0, 128000, ['text']),
};

function basetenModel(id, name, inputCost, outputCost, cacheReadCost, contextWindow, input) {
  return {
    id,
    name,
    provider: 'baseten',
    api: 'openai-completions',
    baseUrl: BASETEN_BASE_URL,
    reasoning: true,
    input,
    cost: { input: inputCost, output: outputCost, cacheRead: cacheReadCost, cacheWrite: 0 },
    contextWindow,
    maxTokens: contextWindow,
  };
}
const ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME = 'DARI_ROUTING_INTERNAL_TOKEN';
const ROUTER_ORGANIZATION_HEADER = 'X-Dari-Organization-Id';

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
  const rawModel = buildModel(piAi, request.model_json || request.modelJson || {});
  const model = applyInternalRoutingTarget(settings, rawModel);
  const context = await hydrateImageInputs(buildContext(request.context_json || request.contextJson || {}), settings);
  const routingMetadata = {};
  const options = buildOptions(request.options_json || request.optionsJson || {}, settings, model, routingMetadata);
  const startedAt = new Date();
  const message = await piAi.complete(model, context, options);
  const endedAt = new Date();
  const cost = buildProviderCost(message, model, startedAt, endedAt, settings, piAi, routingMetadata);
  const contextOverflow = typeof piAi.isContextOverflow === 'function'
    ? piAi.isContextOverflow(message, model.contextWindow)
    : false;
  if (request.kind === 'compaction') return { kind: 'raw_result', result_json: message, cost_json: cost, context_overflow: contextOverflow };
  return { kind: 'assistant_message', message_json: message, cost_json: cost, context_overflow: contextOverflow };
}

function buildModel(piAi, modelJson) {
  const rawId = requireString(modelJson.id, 'model_json.id');
  const explicitBaseUrl = optionalString(modelJson.baseUrl) || optionalString(modelJson.base_url);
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

function buildOptions(optionsJson, settings, model, routingMetadata) {
  const apiKey = resolveApiKey(settings, model);
  return {
    ...optionsJson,
    apiKey,
    timeoutMs: (settings.timeout_seconds || 1800) * 1000,
    maxRetries: 0,
    onPayload: async (payload) => prepareProviderPayload(payload, model),
    onResponse: async (response) => captureRoutingResponseMetadata(response, model, routingMetadata),
  };
}

function prepareProviderPayload(payload, model) {
  return removeUnstoredOpenAIResponseItems(payload, model);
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

function buildProviderCost(message, model, startedAt, endedAt, settings, piAi, routingMetadata) {
  const usage = message?.usage;
  if (!usage) return null;
  const routedModelId = isDariRoutingModel(model)
    ? optionalString(routingMetadata.selectedModel) || optionalString(message.responseModel)
    : undefined;
  const cost = routedModelId
    ? routedUsageCost(piAi, routedModelId, usage)
    : directUsageCost(model, usage);
  if (!cost || typeof cost.total !== 'number') return null;
  const provider = normalizeCostProvider(routedModelId ? inferProvider(routedModelId) : model.provider);
  const recordedModel = routedModelId || optionalString(model.dariRequestModelId) || optionalString(message.model) || model.id;
  return {
    provider,
    model: qualifyModelId(provider, recordedModel),
    input_tokens: optionalInteger(usage.input) || 0,
    cached_input_tokens: optionalInteger(usage.cacheRead) || 0,
    reasoning_tokens: 0,
    output_tokens: optionalInteger(usage.output) || 0,
    total_cost_usd: String(cost.total),
    started_at: startedAt.toISOString(), ended_at: endedAt.toISOString(),
    provider_request_id: optionalString(message.responseId) || null,
    input_cost_usd: optionalCostString(cost.input), cached_input_cost_usd: optionalCostString(cost.cacheRead),
    reasoning_cost_usd: '0', output_cost_usd: optionalCostString(cost.output),
    metadata_json: {
      api: optionalString(message.api),
      provider: optionalString(message.provider) || model.provider,
      ...(routedModelId ? { requested_model: 'dari/routing', selected_model: routedModelId } : {}),
    },
    managed: routedModelId && routingMetadata.providerKeySource
      ? routingMetadata.providerKeySource === 'managed'
      : settings.llm_api_key_managed !== false,
  };
}

function captureRoutingResponseMetadata(response, model, routingMetadata) {
  if (!isDariRoutingModel(model)) return;
  const headers = response?.headers;
  if (!headers || typeof headers !== 'object') return;
  const selectedModel = headerValue(headers, 'x-dari-selected-model');
  const providerKeySource = headerValue(headers, 'x-dari-provider-key-source');
  if (selectedModel) routingMetadata.selectedModel = selectedModel;
  if (providerKeySource === 'managed' || providerKeySource === 'user') {
    routingMetadata.providerKeySource = providerKeySource;
  }
}

function headerValue(headers, name) {
  const directGet = typeof headers.get === 'function' ? headers.get(name) : undefined;
  if (typeof directGet === 'string' && directGet) return directGet;
  const wanted = name.toLowerCase();
  for (const [key, value] of Object.entries(headers)) {
    if (key.toLowerCase() === wanted && typeof value === 'string') return value;
  }
  return undefined;
}

function directUsageCost(model, usage) {
  if (usage.cost && typeof usage.cost.total === 'number') return usage.cost;
  return usageCostFromRates(model.cost, usage);
}

function routedUsageCost(piAi, selectedModelId, usage) {
  const provider = inferProvider(selectedModelId);
  const nativeId = costLookupNativeModelId(provider, selectedModelId);
  const normalizedNativeId = normalizeNativeModelId(provider, nativeId);
  const registered = resolveRegisteredModel(piAi, provider, selectedModelId, nativeId, normalizedNativeId);
  return usageCostFromRates(registered?.cost, usage) || usage.cost;
}

function usageCostFromRates(rates, usage) {
  if (!rates || typeof rates !== 'object') return null;
  const inputRate = optionalNumber(rates.input) || 0;
  const outputRate = optionalNumber(rates.output) || 0;
  const cacheReadRate = optionalNumber(rates.cacheRead) || 0;
  const cacheWriteRate = optionalNumber(rates.cacheWrite) || 0;
  if (inputRate === 0 && outputRate === 0 && cacheReadRate === 0 && cacheWriteRate === 0) return null;
  const input = optionalInteger(usage.input) || 0;
  const output = optionalInteger(usage.output) || 0;
  const cacheRead = optionalInteger(usage.cacheRead) || 0;
  const cacheWrite = optionalInteger(usage.cacheWrite) || 0;
  const cost = {
    input: pricedTokens(inputRate, input),
    output: pricedTokens(outputRate, output),
    cacheRead: pricedTokens(cacheReadRate, cacheRead),
    cacheWrite: pricedTokens(cacheWriteRate, cacheWrite),
  };
  return { ...cost, total: roundedCost(cost.input + cost.output + cost.cacheRead + cost.cacheWrite) };
}

function pricedTokens(rate, tokens) {
  return roundedCost((optionalNumber(rate) || 0) * tokens / 1_000_000);
}

function roundedCost(value) {
  return Number(value.toPrecision(15));
}

function costLookupNativeModelId(provider, modelId) {
  if (provider === 'baseten' && modelId.startsWith('baseten/')) return modelId.slice('baseten/'.length);
  return nativeModelId(provider, modelId);
}

function inferProvider(modelId, explicitBaseUrl) {
  if (explicitBaseUrl) return DEFAULT_PROVIDER;
  if (modelId.startsWith('openai/')) return 'openai';
  if (modelId.startsWith('anthropic/')) return 'anthropic';
  return DEFAULT_PROVIDER;
}

function nativeModelId(provider, modelId) {
  const prefix = `${provider}/`;
  return modelId.startsWith(prefix) ? modelId.slice(prefix.length) : modelId;
}

function normalizeNativeModelId(provider, modelId) {
  if (provider !== 'anthropic') return modelId;
  return modelId.replace(/(?<=\d)\.(?=\d)/g, '-');
}

function basetenModelMetadata(provider, nativeId) {
  if (provider !== DEFAULT_PROVIDER) return undefined;
  return BASETEN_MODEL_METADATA[nativeId];
}

function resolveRegisteredModel(piAi, provider, rawId, nativeId, normalizedNativeId) {
  const registered = piAi.getModel
    ? (
      piAi.getModel(provider, nativeId)
      || (normalizedNativeId === nativeId ? undefined : piAi.getModel(provider, normalizedNativeId))
      || piAi.getModel(provider, rawId)
      || (isDirectProvider(provider) ? undefined : piAi.getModel(DEFAULT_PROVIDER, rawId))
    )
    : undefined;
  return basetenModelMetadata(provider, normalizedNativeId) || registered;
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
  return BASETEN_BASE_URL;
}

function resolveApiKey(settings, model) {
  const provider = model.provider;
  const keyEnv = PROVIDER_KEY_ENV[provider] || PROVIDER_KEY_ENV.baseten;
  const suppliedApiKey = stripOrNone(settings.llm_api_key);
  const suppliedName = normalizeCredentialName(settings.llm_api_key_name);
  const managed = settings.llm_api_key_managed !== false;

  if (suppliedApiKey) {
    if (suppliedName === ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME) {
      requireRoutingTokenModel(model);
      return suppliedApiKey;
    }
    if (managed && suppliedName && suppliedName !== keyEnv) {
      throw new Error(`${keyEnv} is required for LLM provider execution; managed ${suppliedName} was resolved but the model uses ${provider}.`);
    }
    return suppliedApiKey;
  }

  const providerEnvApiKey = stripOrNone(process.env[keyEnv]);
  if (providerEnvApiKey) return providerEnvApiKey;

  throw new Error(`${keyEnv} is required for LLM provider execution.`);
}

function applyInternalRoutingTarget(settings, model) {
  if (normalizeCredentialName(settings.llm_api_key_name) !== ROUTING_INTERNAL_TOKEN_CREDENTIAL_NAME) {
    return model;
  }
  requireRoutingTokenModel(model);
  const target = routingTargetConfig(settings);
  return {
    ...model,
    baseUrl: target.baseUrl,
    headers: { [ROUTER_ORGANIZATION_HEADER]: target.organizationId },
  };
}

function requireRoutingTokenModel(model) {
  if (!isDariRoutingModel(model)) {
    throw new Error('DARI_ROUTING_INTERNAL_TOKEN can only be used with the Dari routing model.');
  }
}

function routingTargetConfig(settings) {
  const routingBaseUrl = normalizedRoutingBaseUrl(settings.routing_base_url);
  const routerId = stripOrNone(settings.routing_router_id);
  const organizationId = stripOrNone(settings.routing_organization_id);
  if (!routingBaseUrl || !routerId || !organizationId) {
    throw new Error('Dari routing target metadata is required for router-backed provider execution.');
  }
  return { baseUrl: `${routingBaseUrl}/${routerId}`, organizationId };
}

function normalizedRoutingBaseUrl(value) {
  const raw = stripOrNone(value);
  if (!raw) return undefined;
  const url = new URL(raw);
  url.pathname = url.pathname.replace(/\/+$/, '');
  url.search = '';
  url.hash = '';
  return url.toString().replace(/\/+$/, '');
}

function isDariRoutingModel(model) {
  return model.dariRequestModelId === 'dari/routing' || model.id === 'dari/routing';
}

function normalizeCostProvider(provider) {
  return provider === 'openai' || provider === 'anthropic' ? provider : 'baseten';
}

function qualifyModelId(provider, modelId) {
  if ((provider === 'openai' || provider === 'anthropic' || provider === 'baseten') && !modelId.startsWith(`${provider}/`)) return `${provider}/${modelId}`;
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
