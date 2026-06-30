type Provider = "openai" | "anthropic" | "fireworks";
type ScenarioName = "conversation-key" | "conversation-no-key" | "dynamic-prefix-key";

type UsageSample = {
  provider: Provider;
  scenario: ScenarioName;
  index: number;
  inputTokens: number;
  outputTokens: number;
  cachedTokens: number;
  cacheCreationTokens: number;
  elapsedMs: number;
};

type ConversationState = {
  systemPrefix: string;
  messages: Array<{ role: "user" | "assistant"; content: string }>;
};

const OPENAI_URL = "https://api.openai.com/v1/chat/completions";
const ANTHROPIC_URL = "https://api.anthropic.com/v1/messages";
const FIREWORKS_URL = "https://api.fireworks.ai/inference/v1/chat/completions";

const providerFilter = envList("CACHE_BENCH_PROVIDERS", ["openai", "anthropic"]).filter(isProvider);
const scenarioFilter = envList("CACHE_BENCH_SCENARIOS", [
  "conversation-key",
  "conversation-no-key",
  "dynamic-prefix-key"
]).filter(isScenario);
const samples = positiveInt("CACHE_BENCH_SAMPLES", 30);
const warmups = nonnegativeInt("CACHE_BENCH_WARMUPS", 2);
const delayMs = positiveInt("CACHE_BENCH_DELAY_MS", 0);
const prefixTokens = positiveInt("CACHE_BENCH_PREFIX_TOKENS", 5000);
const maxRetries = positiveInt("CACHE_BENCH_RETRIES", 4);
const requestTimeoutMs = positiveInt("CACHE_BENCH_TIMEOUT_MS", 60_000);
const hitFractionThreshold = numberEnv("CACHE_BENCH_HIT_FRACTION_THRESHOLD", 0.5);

async function main(): Promise<void> {
  const allSamples: UsageSample[] = [];

  for (const provider of providerFilter) {
    if (provider === "openai" && !process.env.OPENAI_API_KEY) {
      console.error("Skipping OpenAI: OPENAI_API_KEY is not set.");
      continue;
    }
    if (provider === "anthropic" && !process.env.ANTHROPIC_API_KEY) {
      console.error("Skipping Anthropic: ANTHROPIC_API_KEY is not set.");
      continue;
    }
    if (provider === "fireworks" && !process.env.FIREWORKS_API_KEY) {
      console.error("Skipping Fireworks: FIREWORKS_API_KEY is not set.");
      continue;
    }

    const providerScenarios = scenariosForProvider(provider, scenarioFilter);
    if (provider === "anthropic" && providerScenarios.length < scenarioFilter.length) {
      const skipped = scenarioFilter.filter((scenario) => !providerScenarios.includes(scenario));
      console.error(`Skipping Anthropic scenarios without equivalent key semantics: ${skipped.join(", ")}.`);
    }

    for (const scenario of providerScenarios) {
      console.error(`Running ${provider}/${scenario}: ${warmups} warmups, ${samples} measured samples.`);
      try {
        const conversation = initialConversation(provider, scenario, prefixTokens);
        for (let index = 0; index < warmups + samples; index += 1) {
          const measuredIndex = index - warmups;
          const sample = await sendTurn(provider, scenario, conversation, measuredIndex);
          conversation.messages.push({
            role: "assistant",
            content: `ack ${provider} ${scenario} ${index}`
          });
          if (index >= warmups) {
            allSamples.push(sample);
            console.log(JSON.stringify(sample));
          }
          if (delayMs > 0) await sleep(delayMs);
        }
      } catch (error) {
        console.error(`Skipping ${provider}/${scenario}: ${redact(error instanceof Error ? error.message : String(error))}`);
      }
    }
  }

  console.error(JSON.stringify(summarize(allSamples), null, 2));
}

async function sendTurn(
  provider: Provider,
  scenario: ScenarioName,
  conversation: ConversationState,
  measuredIndex: number
): Promise<UsageSample> {
  const stableSystem =
    scenario === "dynamic-prefix-key"
      ? `Dynamic leading marker: ${Date.now()}-${Math.random()}\n\n${conversation.systemPrefix}`
      : conversation.systemPrefix;
  const userMessage = `Probe turn ${conversation.messages.length + 1}. Answer with one short token.`;
  const messages = [...conversation.messages, { role: "user" as const, content: userMessage }];
  const started = performance.now();
  const result =
    provider === "openai"
      ? await callOpenAI(stableSystem, messages, scenario)
      : provider === "anthropic"
        ? await callAnthropic(stableSystem, messages)
        : await callFireworks(stableSystem, messages, scenario);
  const elapsedMs = Math.round(performance.now() - started);
  conversation.messages.push({ role: "user", content: userMessage });
  return {
    provider,
    scenario,
    index: measuredIndex,
    inputTokens: result.inputTokens,
    outputTokens: result.outputTokens,
    cachedTokens: result.cachedTokens,
    cacheCreationTokens: result.cacheCreationTokens,
    elapsedMs
  };
}

async function callOpenAI(
  systemPrefix: string,
  messages: Array<{ role: "user" | "assistant"; content: string }>,
  scenario: ScenarioName
): Promise<{ inputTokens: number; outputTokens: number; cachedTokens: number; cacheCreationTokens: number }> {
  const tokenLimitField = process.env.OPENAI_TOKEN_LIMIT_FIELD ?? "max_tokens";
  const body: Record<string, unknown> = {
    model: process.env.OPENAI_MODEL ?? "gpt-4.1-mini",
    messages: [{ role: "system", content: systemPrefix }, ...messages],
    temperature: 0
  };
  body[tokenLimitField] = positiveInt("OPENAI_MAX_OUTPUT_TOKENS", 1);
  if (scenario !== "conversation-no-key") {
    body.prompt_cache_key = process.env.OPENAI_PROMPT_CACHE_KEY ?? `cache-bench:${scenario}`;
  }
  if (process.env.OPENAI_PROMPT_CACHE_RETENTION) {
    body.prompt_cache_retention = process.env.OPENAI_PROMPT_CACHE_RETENTION;
  }

  const json = await postJson(
    OPENAI_URL,
    {
      authorization: `Bearer ${process.env.OPENAI_API_KEY}`,
      "content-type": "application/json"
    },
    body
  );
  const usage = record(json.usage);
  const promptDetails = record(usage.prompt_tokens_details);
  return {
    inputTokens: numberValue(usage.prompt_tokens),
    outputTokens: numberValue(usage.completion_tokens),
    cachedTokens: numberValue(promptDetails.cached_tokens),
    cacheCreationTokens: 0
  };
}

async function callAnthropic(
  systemPrefix: string,
  messages: Array<{ role: "user" | "assistant"; content: string }>
): Promise<{ inputTokens: number; outputTokens: number; cachedTokens: number; cacheCreationTokens: number }> {
  const headers: Record<string, string> = {
    "x-api-key": process.env.ANTHROPIC_API_KEY ?? "",
    "anthropic-version": process.env.ANTHROPIC_VERSION ?? "2023-06-01",
    "content-type": "application/json"
  };
  if (process.env.ANTHROPIC_BETA) headers["anthropic-beta"] = process.env.ANTHROPIC_BETA;

  const ttl = process.env.ANTHROPIC_CACHE_TTL;
  const cacheControl = ttl ? { type: "ephemeral", ttl } : { type: "ephemeral" };
  const json = await postJson(ANTHROPIC_URL, headers, {
    model: process.env.ANTHROPIC_MODEL ?? "claude-sonnet-4-5",
    max_tokens: positiveInt("ANTHROPIC_MAX_OUTPUT_TOKENS", 1),
    cache_control: cacheControl,
    system: systemPrefix,
    messages
  });
  const usage = record(json.usage);
  return {
    inputTokens:
      numberValue(usage.input_tokens) +
      numberValue(usage.cache_read_input_tokens) +
      numberValue(usage.cache_creation_input_tokens),
    outputTokens: numberValue(usage.output_tokens),
    cachedTokens: numberValue(usage.cache_read_input_tokens),
    cacheCreationTokens: numberValue(usage.cache_creation_input_tokens)
  };
}

async function callFireworks(
  systemPrefix: string,
  messages: Array<{ role: "user" | "assistant"; content: string }>,
  scenario: ScenarioName
): Promise<{ inputTokens: number; outputTokens: number; cachedTokens: number; cacheCreationTokens: number }> {
  const cacheKey = process.env.FIREWORKS_PROMPT_CACHE_KEY ?? `cache-bench:${scenario}`;
  const headers: Record<string, string> = {
    authorization: `Bearer ${process.env.FIREWORKS_API_KEY}`,
    "content-type": "application/json"
  };
  if (scenario !== "conversation-no-key" && process.env.FIREWORKS_X_SESSION_AFFINITY === "1") {
    headers["x-session-affinity"] = cacheKey;
  }

  const body: Record<string, unknown> = {
    model: process.env.FIREWORKS_MODEL ?? "accounts/fireworks/models/glm-5p2",
    messages: [{ role: "system", content: systemPrefix }, ...messages],
    max_tokens: positiveInt("FIREWORKS_MAX_OUTPUT_TOKENS", 1),
    temperature: 0,
    perf_metrics_in_response: true
  };
  if (scenario !== "conversation-no-key") {
    body.prompt_cache_key = cacheKey;
  }

  const { json, headers: responseHeaders } = await postJsonWithHeaders(FIREWORKS_URL, headers, body);
  const usage = record(json.usage);
  const promptDetails = record(usage.prompt_tokens_details);
  const headerInputTokens = headerNumber(responseHeaders, "fireworks-prompt-tokens");
  const headerCachedTokens = headerNumber(responseHeaders, "fireworks-cached-prompt-tokens");
  return {
    inputTokens: numberValue(usage.prompt_tokens) || headerInputTokens,
    outputTokens: numberValue(usage.completion_tokens),
    cachedTokens: numberValue(promptDetails.cached_tokens) || headerCachedTokens,
    cacheCreationTokens: 0
  };
}

async function postJson(url: string, headers: Record<string, string | undefined>, body: unknown): Promise<Record<string, unknown>> {
  return (await postJsonWithHeaders(url, headers, body)).json;
}

async function postJsonWithHeaders(
  url: string,
  headers: Record<string, string | undefined>,
  body: unknown
): Promise<{ json: Record<string, unknown>; headers: Headers }> {
  let lastError: unknown;
  for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), requestTimeoutMs);
      let response: Response;
      try {
        response = await fetch(url, {
          method: "POST",
          headers: Object.fromEntries(Object.entries(headers).filter(([, value]) => value !== undefined)) as Record<
            string,
            string
          >,
          body: JSON.stringify(body),
          signal: controller.signal
        });
      } finally {
        clearTimeout(timeout);
      }
      const text = await response.text();
      if (!response.ok) {
        if ((response.status === 429 || response.status >= 500) && attempt < maxRetries) {
          await sleep(1000 * 2 ** attempt);
          continue;
        }
        throw new Error(`${response.status} ${response.statusText}: ${redact(text)}`);
      }
      return { json: JSON.parse(text) as Record<string, unknown>, headers: response.headers };
    } catch (error) {
      lastError = error;
      if (attempt < maxRetries) {
        await sleep(1000 * 2 ** attempt);
        continue;
      }
    }
  }
  throw lastError;
}

function initialConversation(provider: Provider, scenario: ScenarioName, targetTokens: number): ConversationState {
  return {
    systemPrefix: makePrefix(provider, scenario, targetTokens),
    messages: []
  };
}

function makePrefix(provider: Provider, scenario: ScenarioName, targetTokens: number): string {
  const targetChars = targetTokens * 4;
  const line = [
    `Cache benchmark prefix for ${provider}/${scenario}.`,
    "This content is intentionally stable and repeated so provider prompt caching can reuse the prefix.",
    "Do not change wording, ordering, or punctuation inside this prefix during the scenario."
  ].join(" ");
  const lines: string[] = [];
  while (lines.join("\n").length < targetChars) {
    lines.push(`${lines.length.toString().padStart(4, "0")} ${line}`);
  }
  return lines.join("\n");
}

function summarize(rows: UsageSample[]): Array<Record<string, unknown>> {
  const grouped = new Map<string, UsageSample[]>();
  for (const row of rows) {
    const key = `${row.provider}/${row.scenario}`;
    grouped.set(key, [...(grouped.get(key) ?? []), row]);
  }
  return [...grouped.entries()].map(([key, group]) => {
    const sortedLatency = [...group].map((row) => row.elapsedMs).sort((a, b) => a - b);
    const inputTokens = sum(group, "inputTokens");
    const cachedTokens = sum(group, "cachedTokens");
    return {
      key,
      samples: group.length,
      requestHitRate: round(group.filter((row) => row.cachedTokens > 0).length / Math.max(1, group.length)),
      substantialRequestHitRate: round(
        group.filter((row) => row.cachedTokens / Math.max(1, row.inputTokens) >= hitFractionThreshold).length /
          Math.max(1, group.length)
      ),
      tokenWeightedCachedFraction: round(cachedTokens / Math.max(1, inputTokens)),
      meanInputTokens: Math.round(inputTokens / Math.max(1, group.length)),
      meanCachedTokens: Math.round(cachedTokens / Math.max(1, group.length)),
      meanCacheCreationTokens: Math.round(sum(group, "cacheCreationTokens") / Math.max(1, group.length)),
      p50LatencyMs: percentile(sortedLatency, 0.5),
      p95LatencyMs: percentile(sortedLatency, 0.95)
    };
  });
}

function sum(rows: UsageSample[], key: keyof UsageSample): number {
  return rows.reduce((total, row) => total + (typeof row[key] === "number" ? row[key] : 0), 0);
}

function percentile(values: number[], p: number): number {
  if (values.length === 0) return 0;
  return values[Math.min(values.length - 1, Math.floor((values.length - 1) * p))];
}

function positiveInt(name: string, fallback: number): number {
  const value = Number(process.env[name]);
  return Number.isFinite(value) && value > 0 ? Math.floor(value) : fallback;
}

function nonnegativeInt(name: string, fallback: number): number {
  const value = Number(process.env[name]);
  return Number.isFinite(value) && value >= 0 ? Math.floor(value) : fallback;
}

function numberEnv(name: string, fallback: number): number {
  const value = Number(process.env[name]);
  return Number.isFinite(value) ? value : fallback;
}

function envList(name: string, fallback: string[]): string[] {
  return (process.env[name] ?? fallback.join(","))
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean);
}

function isProvider(value: string): value is Provider {
  return value === "openai" || value === "anthropic" || value === "fireworks";
}

function isScenario(value: string): value is ScenarioName {
  return value === "conversation-key" || value === "conversation-no-key" || value === "dynamic-prefix-key";
}

function scenariosForProvider(provider: Provider, scenarios: ScenarioName[]): ScenarioName[] {
  if (provider !== "anthropic") return scenarios;
  return scenarios.filter((scenario) => scenario === "conversation-key");
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function numberValue(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function headerNumber(headers: Headers, name: string): number {
  const value = Number(headers.get(name));
  return Number.isFinite(value) ? value : 0;
}

function round(value: number): number {
  return Math.round(value * 1000) / 1000;
}

function redact(text: string): string {
  return text.replace(/sk-[^"\s,}]+/g, "sk-REDACTED").replace(/fw_[^"\s,}]+/g, "fw_REDACTED");
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

void main();
