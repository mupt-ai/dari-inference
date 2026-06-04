#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_ALLOWED_PROVIDERS = ["openai", "anthropic", "openrouter"];
const DEFAULT_ALLOWED_APIS = [
  "openai-responses",
  "openai-completions",
  "anthropic-messages",
];

const packageRoot = path.resolve(import.meta.dirname, "..");
const outputPath = path.join(packageRoot, "app", "generated", "models.json");

const allowedProviders = new Set(
  splitEnv("DARI_ROUTING_MODEL_PROVIDERS", DEFAULT_ALLOWED_PROVIDERS),
);
const allowedApis = new Set(
  splitEnv("DARI_ROUTING_MODEL_APIS", DEFAULT_ALLOWED_APIS),
);

const piAi = await importPiAi();
const models = [];

for (const provider of piAi.getProviders()) {
  if (!allowedProviders.has(provider)) continue;
  for (const model of piAi.getModels(provider)) {
    if (!allowedApis.has(model.api)) continue;
    const input = normalizeInput(model.input);
    if (!input.includes("text")) continue;

    models.push({
      id: `${provider}/${model.id}`,
      object: "model",
      owned_by: modelOwner(provider, model.id),
      name: model.name || model.id,
      provider,
      model_id: model.id,
      api: model.api,
      base_url: model.baseUrl || null,
      input,
      reasoning: model.reasoning === true,
      reasoning_levels: piAi.getSupportedThinkingLevels(model),
      context_window: finiteNumber(model.contextWindow, 4096),
      max_tokens: finiteNumber(model.maxTokens, 4096),
      pricing: {
        input: finiteNumber(model.cost?.input, 0),
        output: finiteNumber(model.cost?.output, 0),
        cache_read: finiteNumber(model.cost?.cacheRead, 0),
        cache_write: finiteNumber(model.cost?.cacheWrite, 0),
      },
    });
  }
}

models.sort((left, right) => left.id.localeCompare(right.id));

const registry = {
  generated_from: "pi-ai",
  model_count: models.length,
  providers: [...allowedProviders].sort(),
  apis: [...allowedApis].sort(),
  models,
};

fs.mkdirSync(path.dirname(outputPath), { recursive: true });
fs.writeFileSync(outputPath, `${JSON.stringify(registry, null, 2)}\n`);
console.log(`Generated ${path.relative(packageRoot, outputPath)} with ${models.length} models.`);

function splitEnv(name, fallback) {
  const raw = process.env[name];
  if (!raw) return fallback;
  return raw
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
}

async function importPiAi() {
  const spec = process.env.DARI_PI_AI_IMPORT || "@earendil-works/pi-ai";
  if (!spec.startsWith("/") && !spec.startsWith(".")) {
    return await import(spec);
  }

  const resolved = path.resolve(spec);
  const candidates = [
    path.join(resolved, "dist", "index.js"),
    path.join(resolved, "src", "index.ts"),
    resolved,
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) {
      return await import(pathToFileURL(candidate).href);
    }
  }
  return await import(pathToFileURL(resolved).href);
}

function normalizeInput(value) {
  if (!Array.isArray(value)) return ["text"];
  const input = value.filter((item) => item === "text" || item === "image");
  return [...new Set(input.length ? input : ["text"])];
}

function modelOwner(provider, modelId) {
  if (provider !== "openrouter") return provider;
  const owner = modelId.split("/")[0]?.replace(/^~/, "");
  return owner || provider;
}

function finiteNumber(value, fallback) {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}
