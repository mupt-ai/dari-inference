import fs from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const resultsDir = path.join(__dirname, "results");
fs.mkdirSync(resultsDir, { recursive: true });

const RUN_ID = `reasoning-cache-${new Date().toISOString().replace(/[:.]/g, "-")}`;
const RAW_PATH = path.join(resultsDir, `${RUN_ID}.jsonl`);
const SUMMARY_PATH = path.join(resultsDir, `${RUN_ID}-summary.json`);

const WAIT_MS = Number(process.env.REASONING_CACHE_WAIT_MS ?? "6000");
const RETRY_WAIT_MS = Number(process.env.REASONING_CACHE_RETRY_WAIT_MS ?? "12000");
const FETCH_TIMEOUT_MS = Number(process.env.REASONING_CACHE_FETCH_TIMEOUT_MS ?? "90000");
const PREFIX_LINES = Number(process.env.REASONING_CACHE_PREFIX_LINES ?? "160");
const MAX_OUTPUT_TOKENS = Number(process.env.REASONING_CACHE_MAX_OUTPUT_TOKENS ?? "96");
const SEQUENCE_PROFILE = process.env.REASONING_CACHE_SEQUENCE_PROFILE ?? "full";
const QUIET_CALL_ROWS = process.env.REASONING_CACHE_QUIET_CALL_ROWS !== "0";
const QUIET_SEQUENCE_ROWS = process.env.REASONING_CACHE_QUIET_SEQUENCE_ROWS !== "0";
const ONLY_MODELS = new Set(
  (process.env.REASONING_CACHE_ONLY_MODELS ?? "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean)
);

const apiKeys = {
  openai: process.env.OPENAI_API_KEY,
  anthropic: process.env.ANTHROPIC_API_KEY,
  fireworks: process.env.FIREWORKS_API_KEY,
};

const catalog = [
  openaiModel("openai/gpt-5.5-pro", "gpt-5.5-pro", ["omitted", "medium", "high", "xhigh"], "medium"),
  openaiModel("openai/gpt-5.5", "gpt-5.5", ["omitted", "off", "none", "low", "medium", "high", "xhigh"]),
  openaiModel("openai/gpt-4.1-mini", "gpt-4.1-mini", ["omitted", "off"]),
  openaiModel("openai/o3", "o3", ["omitted", "off", "none", "minimal", "low", "medium", "high"]),
  openaiModel("openai/o4-mini", "o4-mini", ["omitted", "off", "none", "minimal", "low", "medium", "high"]),
  openaiModel("openai/gpt-5.4-mini", "gpt-5.4-mini", ["omitted", "off", "none", "minimal", "low", "medium", "high", "xhigh"]),
  openaiModel("openai/gpt-5.4-nano", "gpt-5.4-nano", ["omitted", "off", "none", "minimal", "low", "medium", "high", "xhigh"]),
  anthropicModel("anthropic/claude-opus-4-8", "claude-opus-4-8", ["omitted", "off", "low", "medium", "high", "xhigh"], "adaptive"),
  anthropicModel("anthropic/claude-sonnet-4-6", "claude-sonnet-4-6", ["omitted", "off", "low", "medium", "high"], "adaptive"),
  anthropicModel("anthropic/claude-haiku-4-5", "claude-haiku-4-5", ["omitted", "off", "low", "medium", "high"], "budget"),
  fireworksModel("fireworks/deepseek-ai/DeepSeek-V4-Pro", "accounts/fireworks/models/deepseek-v4-pro", ["omitted", "off", "none", "minimal", "low", "medium", "high"]),
  fireworksModel("fireworks/deepseek-ai/DeepSeek-V4-Flash", "accounts/fireworks/models/deepseek-v4-flash", ["omitted", "off", "none", "minimal", "low", "medium", "high"]),
  fireworksModel("fireworks/zai-org/GLM-5.2", "accounts/fireworks/models/glm-5p2", ["omitted", "off", "none", "minimal", "low", "medium", "high"]),
  fireworksModel("fireworks/nvidia/Nemotron-120B-A12B", "accounts/fireworks/models/nemotron-120b-a12b", ["omitted", "off", "none", "high"], "expected-unavailable"),
].filter((model) => ONLY_MODELS.size === 0 || ONLY_MODELS.has(model.id) || ONLY_MODELS.has(model.nativeModel));

const stablePrefix = Array.from({ length: PREFIX_LINES }, (_, index) => {
  const n = String(index + 1).padStart(3, "0");
  return `Reasoning cache identity stable line ${n}: exact prompt-prefix text for provider cache namespace testing, fixed-turn cost prediction, and cache graph calibration.`;
}).join("\n");

const userText =
  "Reply exactly OK. This is a fixed short user request for reasoning-cache identity testing.";

const rows = [];
const unsupportedVariants = new Set();

main().catch((error) => {
  writeRow({ type: "fatal", run_id: RUN_ID, error: error?.stack ?? String(error) });
  process.exitCode = 1;
});

async function main() {
  writeRow({
    type: "run_start",
    run_id: RUN_ID,
    raw_path: RAW_PATH,
    summary_path: SUMMARY_PATH,
    wait_ms: WAIT_MS,
    retry_wait_ms: RETRY_WAIT_MS,
    fetch_timeout_ms: FETCH_TIMEOUT_MS,
    prefix_lines: PREFIX_LINES,
    prefix_chars: stablePrefix.length,
    max_output_tokens: MAX_OUTPUT_TOKENS,
    sequence_profile: SEQUENCE_PROFILE,
    model_count: catalog.length,
    models: catalog.map((model) => ({
      id: model.id,
      provider: model.provider,
      native_model: model.nativeModel,
      variants: model.variants,
    })),
  });

  for (const model of catalog) {
    if (!apiKeys[model.provider]) {
      writeRow({ type: "model_skipped", run_id: RUN_ID, model_id: model.id, reason: `missing ${model.provider} api key` });
      continue;
    }
    await probeModel(model);
  }

  const summary = summarize(rows);
  fs.writeFileSync(SUMMARY_PATH, `${JSON.stringify(summary, null, 2)}\n`);
  writeRow({ type: "run_complete", run_id: RUN_ID, summary_path: SUMMARY_PATH });
}

async function probeModel(model) {
  writeRow({
    type: "model_start",
    run_id: RUN_ID,
    model_id: model.id,
    provider: model.provider,
    native_model: model.nativeModel,
    variants: model.variants,
    notes: model.notes ?? null,
  });

  const sequences = buildSequences(model.variants);
  for (const sequence of sequences) {
    await runSequence(model, sequence);
  }
}

function buildSequences(variants) {
  const unique = [...new Set(variants)];
  const off = unique.find((variant) => ["omitted", "off", "none"].includes(variant)) ?? unique[0];
  const nonOff = unique.find((variant) => !["omitted", "off", "none"].includes(variant));
  const highish =
    unique.find((variant) => variant === "high") ??
    unique.find((variant) => variant === "xhigh") ??
    nonOff;
  const mid =
    unique.find((variant) => variant === "medium") ??
    unique.find((variant) => variant === "low") ??
    nonOff;
  const triad = [...new Set([off, mid, highish].filter(Boolean))];
  const sequences = [];

  for (const variant of unique) {
    sequences.push({ name: `same-${variant}`, variants: [variant, variant] });
  }

  if (off && nonOff) {
    sequences.push({ name: `abab-${off}-${nonOff}`, variants: [off, nonOff, off, nonOff] });
    sequences.push({ name: `abbaba-${off}-${nonOff}`, variants: [off, nonOff, nonOff, off, nonOff, off] });
  }
  if (triad.length >= 3) {
    sequences.push({ name: `abcabc-${triad.join("-")}`, variants: [...triad, ...triad] });
  }
  if (unique.length > 2) {
    sequences.push({ name: "all-variants-repeat", variants: [...unique, ...unique] });
  }

  const nonOffs = unique.filter((variant) => !["omitted", "off", "none"].includes(variant));
  for (const variant of nonOffs) {
    if (off && variant !== nonOff) {
      sequences.push({ name: `abab-${off}-${variant}`, variants: [off, variant, off, variant] });
    }
  }
  if (SEQUENCE_PROFILE === "full") {
    for (let i = 0; i < nonOffs.length; i += 1) {
      for (let j = i + 1; j < nonOffs.length; j += 1) {
        sequences.push({
          name: `abab-${nonOffs[i]}-${nonOffs[j]}`,
          variants: [nonOffs[i], nonOffs[j], nonOffs[i], nonOffs[j]],
        });
      }
    }
  } else if (SEQUENCE_PROFILE !== "core") {
    throw new Error(`Unsupported REASONING_CACHE_SEQUENCE_PROFILE: ${SEQUENCE_PROFILE}`);
  }

  const seen = new Set();
  return sequences.filter((sequence) => {
    const key = `${sequence.name}:${sequence.variants.join(">")}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

async function runSequence(model, sequence) {
  const sequenceId = `${RUN_ID}:${model.id}:${sequence.name}`.replaceAll("/", "_");
  const providerCacheKey = shortCacheKey(sequenceId);
  const sequencePrompt = promptForSequence(providerCacheKey);
  writeRow({
    type: "sequence_start",
    run_id: RUN_ID,
    model_id: model.id,
    sequence_id: sequenceId,
    provider_cache_key: providerCacheKey,
    cache_key_transport: cacheKeyTransport(model),
    prompt_isolation_key: providerCacheKey,
    sequence_name: sequence.name,
    sequence_variants: sequence.variants,
  });
  for (let index = 0; index < sequence.variants.length; index += 1) {
    const variant = sequence.variants[index];
    if (unsupportedVariants.has(unsupportedKey(model, variant))) {
      const skipped = baseRow({
        model,
        sequence,
        sequenceId,
        providerCacheKey,
        stepIndex: index + 1,
        variant,
        elapsedMs: 0,
        status: 0,
        error: "skipped after provider reported this reasoning variant unsupported",
      });
      rows.push(skipped);
      writeRow(skipped);
      continue;
    }
    const row = await callModel({ model, sequence, sequenceId, providerCacheKey, sequencePrompt, stepIndex: index + 1, variant });
    writeRow(row);
    if (isUnsupportedReasoningError(row)) {
      unsupportedVariants.add(unsupportedKey(model, variant));
    }
    await sleep(WAIT_MS);
  }
}

async function callModel({ model, sequence, sequenceId, providerCacheKey, sequencePrompt, stepIndex, variant }) {
  const started = Date.now();
  try {
    const response =
      model.provider === "openai"
        ? await callOpenAi(model, providerCacheKey, sequencePrompt, variant)
        : model.provider === "anthropic"
          ? await callAnthropic(model, sequencePrompt, variant)
          : await callFireworks(model, providerCacheKey, sequencePrompt, variant);
    return normalizeResponse({
      model,
      sequence,
      sequenceId,
      providerCacheKey,
      stepIndex,
      variant,
      elapsedMs: Date.now() - started,
      response,
    });
  } catch (error) {
    return baseRow({ model, sequence, sequenceId, providerCacheKey, stepIndex, variant, elapsedMs: Date.now() - started, status: 0, error: error?.message ?? String(error) });
  }
}

async function callOpenAi(model, providerCacheKey, sequencePrompt, variant) {
  const body = {
    model: model.nativeModel,
    prompt_cache_key: providerCacheKey,
    input: [
      { role: "system", content: [{ type: "input_text", text: sequencePrompt }] },
      { role: "user", content: [{ type: "input_text", text: userText }] },
    ],
    max_output_tokens: maxOutputTokens(model, variant),
    store: false,
  };
  const effective = openAiEffectiveReasoning(model, variant);
  if (effective) {
    body.reasoning = { effort: effective };
  }
  if (body.prompt_cache_key !== providerCacheKey) {
    throw new Error("OpenAI probe request missing prompt_cache_key");
  }
  return await postJson("https://api.openai.com/v1/responses", {
    authorization: `Bearer ${apiKeys.openai}`,
  }, body);
}

async function callAnthropic(model, sequencePrompt, variant) {
  const body = {
    model: model.nativeModel,
    max_tokens: anthropicMaxTokens(model, variant),
    system: [{ type: "text", text: sequencePrompt, cache_control: { type: "ephemeral" } }],
    messages: [{ role: "user", content: userText }],
  };
  const thinking = anthropicThinking(model, variant);
  if (thinking) Object.assign(body, thinking);
  return await postJson("https://api.anthropic.com/v1/messages", {
    "x-api-key": apiKeys.anthropic,
    "anthropic-version": "2023-06-01",
  }, body);
}

async function callFireworks(model, providerCacheKey, sequencePrompt, variant) {
  const body = {
    model: model.nativeModel,
    messages: [
      { role: "system", content: sequencePrompt },
      { role: "user", content: userText },
    ],
    max_tokens: MAX_OUTPUT_TOKENS,
  };
  if (!["omitted", "off"].includes(variant)) {
    body.reasoning_effort = variant;
  }
  return await postJson("https://api.fireworks.ai/inference/v1/chat/completions", {
    authorization: `Bearer ${apiKeys.fireworks}`,
    session_id: providerCacheKey,
    "x-client-request-id": providerCacheKey,
    "x-session-affinity": providerCacheKey,
  }, body);
}

async function postJson(url, headers, body) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "content-type": "application/json", ...headers },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    const text = await response.text();
    let json;
    try {
      json = JSON.parse(text);
    } catch {
      json = { raw: text.slice(0, 1200) };
    }
    return { status: response.status, json };
  } catch (error) {
    if (error?.name === "AbortError") {
      throw new Error(`request timed out after ${FETCH_TIMEOUT_MS}ms`);
    }
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function normalizeResponse({ model, sequence, sequenceId, providerCacheKey, stepIndex, variant, elapsedMs, response }) {
  const row = baseRow({
    model,
    sequence,
    sequenceId,
    providerCacheKey,
    stepIndex,
    variant,
    elapsedMs,
    status: response.status,
    error: response.json?.error?.message ?? null,
  });
  const usage = response.json?.usage ?? {};
  if (model.provider === "openai") {
    Object.assign(row, {
      input_tokens: usage.input_tokens ?? null,
      cached_tokens: usage.input_tokens_details?.cached_tokens ?? null,
      output_tokens: usage.output_tokens ?? null,
      reasoning_tokens: usage.output_tokens_details?.reasoning_tokens ?? null,
      total_tokens: usage.total_tokens ?? null,
    });
  } else if (model.provider === "anthropic") {
    Object.assign(row, {
      input_tokens: usage.input_tokens ?? null,
      cache_creation_input_tokens: usage.cache_creation_input_tokens ?? null,
      cache_read_input_tokens: usage.cache_read_input_tokens ?? null,
      cache_creation_5m_input_tokens: usage.cache_creation?.ephemeral_5m_input_tokens ?? null,
      cache_creation_1h_input_tokens: usage.cache_creation?.ephemeral_1h_input_tokens ?? null,
      output_tokens: usage.output_tokens ?? null,
      reasoning_tokens: usage.output_tokens_details?.thinking_tokens ?? null,
      total_tokens:
        typeof usage.input_tokens === "number" && typeof usage.output_tokens === "number"
          ? usage.input_tokens + usage.output_tokens + (usage.cache_creation_input_tokens ?? 0) + (usage.cache_read_input_tokens ?? 0)
          : null,
    });
  } else {
    Object.assign(row, {
      input_tokens: usage.prompt_tokens ?? null,
      cached_tokens: usage.prompt_tokens_details?.cached_tokens ?? null,
      output_tokens: usage.completion_tokens ?? null,
      total_tokens: usage.total_tokens ?? null,
    });
  }
  row.cache_hit_tokens = cacheHitTokens(row);
  row.cache_write_tokens = cacheWriteTokens(row);
  rows.push(row);
  return row;
}

function baseRow({ model, sequence, sequenceId, providerCacheKey, stepIndex, variant, elapsedMs, status, error }) {
  return {
    type: "call",
    run_id: RUN_ID,
    timestamp: new Date().toISOString(),
    model_id: model.id,
    provider: model.provider,
    native_model: model.nativeModel,
    sequence_id: sequenceId,
    provider_cache_key: providerCacheKey,
    cache_key_transport: cacheKeyTransport(model),
    prompt_isolation_key: providerCacheKey,
    sequence_name: sequence.name,
    sequence_step: stepIndex,
    sequence_length: sequence.variants.length,
    variant,
    provider_reasoning_payload: providerReasoningPayloadKind(model, variant),
    elapsed_ms: elapsedMs,
    status,
    error,
  };
}

function writeRow(row) {
  fs.appendFileSync(RAW_PATH, `${JSON.stringify(row)}\n`);
  if (QUIET_CALL_ROWS && row.type === "call") return;
  if (QUIET_SEQUENCE_ROWS && row.type === "sequence_start") return;
  console.log(JSON.stringify(row));
}

function isUnsupportedReasoningError(row) {
  const error = String(row.error ?? "").toLowerCase();
  return (
    row.status === 400 &&
    (error.includes("unsupported value") ||
      error.includes("not supported") ||
      error.includes("unsupported_reasoning"))
  );
}

function unsupportedKey(model, variant) {
  return `${model.id}\u0000${variant}`;
}

function summarize(callRows) {
  const byModel = new Map();
  for (const row of callRows.filter((item) => item.type === "call")) {
    const model = getGroup(byModel, row.model_id, () => ({ model_id: row.model_id, provider: row.provider, native_model: row.native_model, calls: 0, errors: 0, by_variant: {}, by_sequence: {} }));
    model.calls += 1;
    if (row.status < 200 || row.status >= 300 || row.error) model.errors += 1;
    const variant = getGroupObject(model.by_variant, row.variant, () => ({ calls: 0, hits: 0, writes: 0, max_cache_hit_tokens: 0, max_cache_write_tokens: 0, input_tokens: [], output_tokens: [], reasoning_tokens: [] }));
    variant.calls += 1;
    if ((row.cache_hit_tokens ?? 0) > 0) variant.hits += 1;
    if ((row.cache_write_tokens ?? 0) > 0) variant.writes += 1;
    variant.max_cache_hit_tokens = Math.max(variant.max_cache_hit_tokens, row.cache_hit_tokens ?? 0);
    variant.max_cache_write_tokens = Math.max(variant.max_cache_write_tokens, row.cache_write_tokens ?? 0);
    if (typeof row.input_tokens === "number") variant.input_tokens.push(row.input_tokens);
    if (typeof row.output_tokens === "number") variant.output_tokens.push(row.output_tokens);
    if (typeof row.reasoning_tokens === "number") variant.reasoning_tokens.push(row.reasoning_tokens);
    const sequence = getGroupObject(model.by_sequence, row.sequence_name, () => []);
    sequence.push({
      step: row.sequence_step,
      variant: row.variant,
      status: row.status,
      cache_hit_tokens: row.cache_hit_tokens,
      cache_write_tokens: row.cache_write_tokens,
      input_tokens: row.input_tokens,
      output_tokens: row.output_tokens,
      reasoning_tokens: row.reasoning_tokens,
      error: row.error,
    });
  }
  return { run_id: RUN_ID, raw_path: RAW_PATH, models: [...byModel.values()] };
}

function cacheHitTokens(row) {
  if (typeof row.cached_tokens === "number") return row.cached_tokens;
  if (typeof row.cache_read_input_tokens === "number") return row.cache_read_input_tokens;
  return null;
}

function cacheWriteTokens(row) {
  if (typeof row.cache_creation_input_tokens === "number") return row.cache_creation_input_tokens;
  return null;
}

function anthropicThinking(model, variant) {
  if (variant === "omitted") return null;
  if (variant === "off") return { thinking: { type: "disabled" } };
  if (model.anthropicThinking === "adaptive") {
    return {
      thinking: { type: "adaptive", display: "summarized" },
      output_config: { effort: variant },
    };
  }
  return {
    thinking: {
      type: "enabled",
      budget_tokens: anthropicBudget(variant),
      display: "summarized",
    },
  };
}

function openAiEffectiveReasoning(model, variant) {
  if (variant === "omitted") return model.implicitReasoning ?? null;
  if (variant === "off") return null;
  return variant;
}

function providerReasoningPayloadKind(model, variant) {
  if (model.provider === "openai") {
    const effort = openAiEffectiveReasoning(model, variant);
    return effort ? `reasoning.effort=${effort}` : "reasoning omitted";
  }
  if (model.provider === "anthropic") {
    if (variant === "omitted") return "thinking omitted";
    if (variant === "off") return "thinking.type=disabled";
    if (model.anthropicThinking === "adaptive") return `thinking.type=adaptive + output_config.effort=${variant}`;
    return `thinking.type=enabled budget=${anthropicBudget(variant)}`;
  }
  if (model.provider === "fireworks") {
    if (["omitted", "off"].includes(variant)) return "reasoning_effort omitted";
    return `reasoning_effort=${variant}`;
  }
  return "unknown";
}

function cacheKeyTransport(model) {
  if (model.provider === "openai") return "openai.prompt_cache_key";
  if (model.provider === "anthropic") return "anthropic.cache_control";
  if (model.provider === "fireworks") return "fireworks.session_affinity_headers";
  return "unknown";
}

function anthropicMaxTokens(model, variant) {
  const outputCap = maxOutputTokens(model, variant);
  if (variant === "omitted" || variant === "off") return outputCap;
  if (model.anthropicThinking === "adaptive") return outputCap;
  return anthropicBudget(variant) + outputCap;
}

function anthropicBudget(variant) {
  if (variant === "minimal") return 1024;
  if (variant === "low") return 2048;
  if (variant === "medium") return 8192;
  if (variant === "high") return 16384;
  return 1024;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function maxOutputTokens(_model, variant) {
  if (variant === "xhigh") return Math.max(MAX_OUTPUT_TOKENS, 256);
  if (variant === "high") return Math.max(MAX_OUTPUT_TOKENS, 160);
  return MAX_OUTPUT_TOKENS;
}

function getGroup(map, key, init) {
  if (!map.has(key)) map.set(key, init());
  return map.get(key);
}

function getGroupObject(object, key, init) {
  object[key] ??= init();
  return object[key];
}

function shortCacheKey(value) {
  return `rc_${createHash("sha256").update(value).digest("hex").slice(0, 48)}`;
}

function promptForSequence(providerCacheKey) {
  return `Sequence isolation key: ${providerCacheKey}\n${stablePrefix}`;
}

function openaiModel(id, nativeModel, variants, implicitReasoning = null) {
  return { id, provider: "openai", nativeModel, variants, implicitReasoning };
}

function anthropicModel(id, nativeModel, variants, anthropicThinking) {
  return { id, provider: "anthropic", nativeModel, variants, anthropicThinking };
}

function fireworksModel(id, nativeModel, variants, notes) {
  return { id, provider: "fireworks", nativeModel, variants, notes };
}
