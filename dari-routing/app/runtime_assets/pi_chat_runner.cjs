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
    try {
      const stream = piAi.streamSimple(model, context, options);
      for await (const event of stream) {
        process.stdout.write(`${JSON.stringify({ event: normalizeStreamEvent(event, model) })}\n`);
      }
    } catch (error) {
      process.stdout.write(`${JSON.stringify({ event: { type: 'error', error: normalizeError(error, model) } })}\n`);
    }
    return;
  }

  try {
    const message = await piAi.completeSimple(model, context, options);
    if (message && message.stopReason === 'error') {
      process.stdout.write(JSON.stringify({ error: normalizeMessageError(message, model) }));
      process.exitCode = 1;
      return;
    }
    process.stdout.write(JSON.stringify({ message }));
  } catch (error) {
    process.stdout.write(JSON.stringify({ error: normalizeError(error, model) }));
    process.exitCode = 1;
  }
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk));
  }
  return Buffer.concat(chunks).toString('utf8');
}

async function importPiAi() {
  const spec = process.env.DARI_PI_AI_IMPORT || '@mupt-ai/pi-ai';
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

function normalizeStreamEvent(event, model) {
  if (!event || event.type !== 'error') return event;
  return {
    ...event,
    error: normalizeMessageError(event.error, model),
  };
}

function normalizeMessageError(message, model) {
  const rawMessage = optionalString(message && message.errorMessage) || optionalString(message && message.message);
  return normalizeErrorLike({
    rawMessage,
    status: message && message.status,
    code: message && message.code,
    type: message && message.type,
    param: message && message.param,
    metadata: providerMetadataFromMessage(rawMessage),
  }, model);
}

function normalizeError(error, model) {
  return normalizeErrorLike({
    rawMessage: optionalString(error && error.message) || String(error || ''),
    status: error && error.status,
    code: error && (error.code || (error.error && error.error.code)),
    type: error && (error.type || (error.error && error.error.type)),
    param: error && (error.param || (error.error && error.error.param)),
    metadata: error && error.error && error.error.metadata,
  }, model);
}

function normalizeErrorLike(error, model) {
  const metadata = coerceProviderMetadata(error.metadata);
  const status = optionalStatus(error.status) || optionalStatus(metadata && metadata.status);
  const code = publicErrorCode(status);
  return {
    message: publicErrorMessage(code, metadata, error.rawMessage),
    type: code === 'provider_bad_request' ? 'invalid_request_error' : 'server_error',
    code,
    status: status || 502,
    provider: optionalString(model && model.provider),
    api: optionalString(model && model.api),
    model: optionalString(model && model.id),
    ...(metadata ? { metadata } : {}),
  };
}

function publicErrorCode(status) {
  if (status === 400) return 'provider_bad_request';
  if (status === 401 || status === 403) return 'provider_auth_failed';
  if (status === 408 || status === 504) return 'provider_timeout';
  if (status === 429) return 'provider_rate_limited';
  return 'provider_execution_failed';
}

function publicErrorMessage(code, metadata, rawMessage) {
  if (metadata) return 'Provider returned error';
  if (code === 'provider_auth_failed') return 'Provider authentication failed. Check the provider API key for this request.';
  if (code === 'provider_timeout') return 'Provider request timed out.';
  if (code === 'provider_rate_limited') return 'Provider rate limit exceeded.';
  if (code === 'provider_bad_request') return providerMessage(rawMessage) || 'Provider rejected the request.';
  return 'Provider request failed.';
}

function providerMetadataFromMessage(message) {
  if (!message) return undefined;
  const raw = extractJsonAfterLastNewline(message);
  if (raw === undefined) return undefined;
  return { raw };
}

function extractJsonAfterLastNewline(message) {
  const index = message.lastIndexOf('\n');
  if (index === -1) return undefined;
  const candidate = message.slice(index + 1).trim();
  if (!candidate.startsWith('{') && !candidate.startsWith('[')) return undefined;
  try {
    return JSON.stringify(JSON.parse(candidate), null, 2);
  } catch {
    return candidate;
  }
}

function coerceProviderMetadata(metadata) {
  if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata)) return undefined;
  return metadata;
}

function providerMessage(message) {
  if (!message) return undefined;
  const firstLine = message.split('\n', 1)[0].trim();
  if (!firstLine || firstLine.includes('pi-ai') || firstLine.includes('@mupt-ai')) return undefined;
  return firstLine;
}

function optionalStatus(value) {
  return typeof value === 'number' && value >= 400 && value <= 599 ? value : undefined;
}

main().catch((error) => {
  process.stdout.write(JSON.stringify({ error: normalizeError(error, undefined) }));
  process.exit(1);
});
