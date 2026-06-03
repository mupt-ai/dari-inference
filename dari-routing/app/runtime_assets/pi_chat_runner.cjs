#!/usr/bin/env node
const fs = require('node:fs/promises');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1';
const OPENAI_BASE_URL = 'https://api.openai.com/v1';
const ANTHROPIC_BASE_URL = 'https://api.anthropic.com';
const DEFAULT_PROVIDER = 'openrouter';
const DEFAULT_API = 'openai-completions';

async function main() {
  const input = JSON.parse(await readStdin());
  const piAi = await importPiAi();
  const model = buildModel(piAi, input.model || {});
  const context = input.context || { messages: [] };
  const options = {
    ...(input.options || {}),
    timeoutMs: ((input.settings && input.settings.timeout_seconds) || 1800) * 1000,
    maxRetries: 0,
  };

  if (input.mode === 'stream') {
    const stream = piAi.streamSimple(model, context, options);
    for await (const event of stream) {
      process.stdout.write(`${JSON.stringify({ event })}\n`);
    }
    return;
  }

  const message = await piAi.completeSimple(model, context, options);
  process.stdout.write(JSON.stringify({ message }));
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString('utf8');
}

async function importPiAi() {
  const spec = process.env.DARI_PI_AI_IMPORT || '@earendil-works/pi-ai';
  if (spec.startsWith('/') || spec.startsWith('.')) {
    const resolved = path.resolve(spec);
    const distPath = path.join(resolved, 'dist', 'index.js');
    const modulePath = require('node:fs').existsSync(distPath) ? distPath : resolved;
    return await import(pathToFileURL(modulePath).href);
  }
  return await import(spec);
}

function buildModel(piAi, modelJson) {
  const rawId = requireString(modelJson.id, 'model.id');
  const provider = optionalString(modelJson.provider) || inferProvider(rawId);
  const nativeId = nativeModelId(provider, rawId);
  const normalizedNativeId = normalizeNativeModelId(provider, nativeId);
  const registered = resolveRegisteredModel(piAi, provider, rawId, nativeId, normalizedNativeId);
  const resolvedProvider = optionalString(registered && registered.provider) || provider;
  const id = optionalString(modelJson.idOverride) || (registered && registered.id) || normalizedNativeId;
  const api = optionalString(modelJson.api) || (registered && registered.api) || defaultApi(resolvedProvider);

  return {
    ...(registered || {}),
    id,
    name: optionalString(modelJson.name) || (registered && registered.name) || id,
    api,
    provider: resolvedProvider,
    baseUrl: optionalString(modelJson.baseUrl) || (registered && registered.baseUrl) || defaultBaseUrl(resolvedProvider),
    reasoning: optionalBoolean(modelJson.reasoning) ?? (registered && registered.reasoning) ?? false,
    input: coerceInput(modelJson.input) || (registered && registered.input) || ['text'],
    cost: coerceCost(modelJson.cost) || (registered && registered.cost) || { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: optionalNumber(modelJson.contextWindow) || (registered && registered.contextWindow) || 128000,
    maxTokens: optionalNumber(modelJson.maxTokens) || (registered && registered.maxTokens) || 16384,
    headers: coerceStringRecord(modelJson.headers) || (registered && registered.headers),
    compat: modelJson.compat ?? (registered && registered.compat),
  };
}

function inferProvider(modelId) {
  if (modelId.startsWith('openai/')) return 'openai';
  if (modelId.startsWith('anthropic/')) return 'anthropic';
  if (modelId.startsWith('openrouter/')) return DEFAULT_PROVIDER;
  return DEFAULT_PROVIDER;
}

function nativeModelId(provider, modelId) {
  if (modelId.startsWith('openrouter/')) return modelId.slice('openrouter/'.length);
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
    || (provider === DEFAULT_PROVIDER ? piAi.getModel(DEFAULT_PROVIDER, nativeId) : undefined)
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

function requireString(value, label) {
  if (typeof value === 'string' && value) return value;
  throw new Error(`Expected non-empty string ${label}.`);
}

function optionalString(value) {
  return typeof value === 'string' && value ? value : undefined;
}

function optionalBoolean(value) {
  return typeof value === 'boolean' ? value : undefined;
}

function optionalNumber(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function coerceInput(value) {
  if (!Array.isArray(value)) return undefined;
  const input = value.filter((item) => item === 'text' || item === 'image');
  return input.length ? input : undefined;
}

function coerceCost(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  return {
    input: optionalNumber(value.input) || 0,
    output: optionalNumber(value.output) || 0,
    cacheRead: optionalNumber(value.cacheRead) || 0,
    cacheWrite: optionalNumber(value.cacheWrite) || 0,
  };
}

function coerceStringRecord(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined;
  const out = {};
  for (const [key, item] of Object.entries(value)) {
    if (typeof item === 'string') out[key] = item;
  }
  return Object.keys(out).length ? out : undefined;
}

main().catch((error) => {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
});
