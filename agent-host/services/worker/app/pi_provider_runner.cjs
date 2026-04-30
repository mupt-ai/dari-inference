#!/usr/bin/env node
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1';
const DEFAULT_PROVIDER = 'openrouter';
const DEFAULT_API = 'openai-completions';

async function main() {
  const input = JSON.parse(await fs.readFile('/dev/stdin', 'utf8'));
  const piAi = await importPiAi();
  const result = await runProviderCall(piAi, input.request, input.settings || {});
  process.stdout.write(JSON.stringify(result));
}

async function importPiAi() {
  const spec = process.env.DARI_PI_AI_IMPORT || '/opt/dari-pi-sdk/node_modules/@mariozechner/pi-ai';
  if (spec.startsWith('/') || spec.startsWith('.')) {
    const resolved = path.resolve(spec);
    const modulePath = require('node:fs').existsSync(path.join(resolved, 'dist', 'index.js')) ? path.join(resolved, 'dist', 'index.js') : resolved;
    return await import(pathToFileURL(modulePath).href);
  }
  try { return await import(spec); } catch (first) {
    if (spec === '@mupt-ai/pi-ai') return await import('@mariozechner/pi-ai');
    throw first;
  }
}

async function runProviderCall(piAi, request, settings) {
  const model = buildModel(piAi, request.model_json || request.modelJson || {});
  const context = await hydrateImageInputs(buildContext(request.context_json || request.contextJson || {}), settings);
  const options = buildOptions(request.options_json || request.optionsJson || {}, settings, model);
  const startedAt = new Date();
  const message = await piAi.complete(model, context, options);
  const endedAt = new Date();
  const cost = buildOpenRouterCost(message, model.id, startedAt, endedAt);
  if (request.kind === 'compaction') return { kind: 'raw_result', result_json: message, cost_json: cost };
  return { kind: 'assistant_message', message_json: message, cost_json: cost };
}

function buildModel(piAi, modelJson) {
  const id = requireString(modelJson.id, 'model_json.id');
  const provider = optionalString(modelJson.provider) || inferProvider(modelJson);
  const registered = piAi.getModel ? piAi.getModel(provider, id) : undefined;
  const api = optionalString(modelJson.api) || registered?.api || DEFAULT_API;
  return {
    ...(registered || {}),
    id,
    name: optionalString(modelJson.name) || registered?.name || id,
    api,
    provider,
    baseUrl: optionalString(modelJson.baseUrl) || registered?.baseUrl || OPENROUTER_BASE_URL,
    reasoning: optionalBoolean(modelJson.reasoning) ?? registered?.reasoning ?? false,
    input: coerceInput(modelJson.input) || registered?.input || ['text'],
    cost: coerceCost(modelJson.cost) || registered?.cost || { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: optionalNumber(modelJson.contextWindow) || registered?.contextWindow || 128000,
    maxTokens: optionalNumber(modelJson.maxTokens) || registered?.maxTokens || 16384,
    headers: coerceStringRecord(modelJson.headers) || registered?.headers,
    compat: modelJson.compat ?? registered?.compat,
  };
}

function buildContext(contextJson) {
  if (!Array.isArray(contextJson.messages)) throw new Error('Expected context_json.messages to be an array.');
  return { systemPrompt: optionalString(contextJson.systemPrompt), messages: contextJson.messages, tools: Array.isArray(contextJson.tools) ? contextJson.tools : undefined };
}

function buildOptions(optionsJson, settings, model) {
  const apiKey = settings.openrouter_api_key || process.env.DARI_MANAGED_OPENROUTER_API_KEY;
  if (!apiKey) throw new Error('DARI_MANAGED_OPENROUTER_API_KEY is required for PI provider execution.');
  return {
    ...optionsJson,
    apiKey,
    timeoutMs: (settings.timeout_seconds || 1800) * 1000,
    maxRetries: 0,
    onPayload: async (payload) => withOpenRouterUsageInclude(payload, model),
  };
}

function withOpenRouterUsageInclude(payload, model) {
  if (model.provider !== DEFAULT_PROVIDER && !String(model.baseUrl || '').includes('openrouter.ai')) return payload;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return payload;
  return { ...payload, usage: { ...((payload.usage && typeof payload.usage === 'object') ? payload.usage : {}), include: true } };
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

function buildOpenRouterCost(message, requestModelId, startedAt, endedAt) {
  const usage = message?.usage; const cost = usage?.cost;
  if (!usage || !cost || typeof cost.total !== 'number') return null;
  return {
    provider: 'openrouter', model: optionalString(message.model) || requestModelId,
    input_tokens: optionalInteger(usage.input) || 0,
    cached_input_tokens: optionalInteger(usage.cacheRead) || 0,
    reasoning_tokens: 0,
    output_tokens: optionalInteger(usage.output) || 0,
    total_cost_usd: String(cost.total),
    started_at: startedAt.toISOString(), ended_at: endedAt.toISOString(),
    provider_request_id: optionalString(message.responseId) || null,
    input_cost_usd: optionalCostString(cost.input), cached_input_cost_usd: optionalCostString(cost.cacheRead),
    reasoning_cost_usd: '0', output_cost_usd: optionalCostString(cost.output),
    metadata_json: { api: optionalString(message.api), provider: optionalString(message.provider) },
  };
}

function inferProvider(modelJson) { return String(modelJson.baseUrl || '').includes('openrouter.ai') ? DEFAULT_PROVIDER : DEFAULT_PROVIDER; }
function requireString(value, label) { if (typeof value === 'string' && value) return value; throw new Error(`Expected non-empty string ${label}.`); }
function optionalString(value) { return typeof value === 'string' && value ? value : undefined; }
function optionalBoolean(value) { return typeof value === 'boolean' ? value : undefined; }
function optionalNumber(value) { return typeof value === 'number' && Number.isFinite(value) ? value : undefined; }
function optionalInteger(value) { return Number.isInteger(value) ? value : undefined; }
function optionalCostString(value) { return typeof value === 'number' && Number.isFinite(value) ? String(value) : null; }
function coerceInput(value) { if (!Array.isArray(value)) return undefined; const input = value.filter(v => v === 'text' || v === 'image'); return input.length ? input : undefined; }
function coerceCost(value) { if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined; return { input: optionalNumber(value.input) || 0, output: optionalNumber(value.output) || 0, cacheRead: optionalNumber(value.cacheRead) || 0, cacheWrite: optionalNumber(value.cacheWrite) || 0 }; }
function coerceStringRecord(value) { if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined; const out = {}; for (const [k, v] of Object.entries(value)) if (typeof v === 'string') out[k] = v; return Object.keys(out).length ? out : undefined; }

main().catch((error) => { console.error(error?.stack || String(error)); process.exit(1); });
