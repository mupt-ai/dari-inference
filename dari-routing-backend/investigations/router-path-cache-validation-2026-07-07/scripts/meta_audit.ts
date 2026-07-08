import { modelMetadataLookup } from "./src/pi";
import { effectiveReasoningForModel } from "./src/reasoning";
import type { ChatCompletionRequest } from "./src/types";

// Synthetic model_configs matching what the control plane resolve sends (from catalog)
const CONFIGS: Record<string, any> = {
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": { provider: "fireworks", native_model_id: "accounts/fireworks/models/deepseek-v4-pro", api: "openai-completions", base_url: "https://api.fireworks.ai/inference/v1", context_window: 1040000, cost: { input: 1.74, output: 3.48 } },
  "fireworks/deepseek-ai/DeepSeek-V4-Flash": { provider: "fireworks", native_model_id: "accounts/fireworks/models/deepseek-v4-flash", api: "openai-completions", base_url: "https://api.fireworks.ai/inference/v1", context_window: 1040000, cost: { input: 0.14, output: 0.28 } },
  "fireworks/zai-org/GLM-5.2": { provider: "fireworks", native_model_id: "accounts/fireworks/models/glm-5p2", api: "openai-completions", base_url: "https://api.fireworks.ai/inference/v1", context_window: 1000000, cost: { input: 1.4, output: 4.4 } },
};

const MODELS = [
  "openai/gpt-5.5", "openai/gpt-4.1-mini", "openai/o3", "openai/o4-mini",
  "openai/gpt-5.4-mini", "openai/gpt-5.4-nano",
  "anthropic/claude-opus-4-8", "anthropic/claude-sonnet-4-6", "anthropic/claude-haiku-4-5",
  "fireworks/deepseek-ai/DeepSeek-V4-Pro", "fireworks/deepseek-ai/DeepSeek-V4-Flash", "fireworks/zai-org/GLM-5.2",
];

// live-observed from provider-direct rerun (accepted / rejected)
const LIVE: Record<string, { ok: string[]; rej: string[] }> = {
  "openai/gpt-5.5": { ok: ["none","low","medium","high","xhigh"], rej: ["minimal"] },
  "openai/gpt-4.1-mini": { ok: [], rej: ["low"] },
  "openai/o3": { ok: ["low","medium","high"], rej: ["none","minimal"] },
  "openai/o4-mini": { ok: ["low","medium","high"], rej: ["none","minimal"] },
  "openai/gpt-5.4-mini": { ok: ["none","low","medium","high","xhigh"], rej: ["minimal"] },
  "openai/gpt-5.4-nano": { ok: ["none","low","medium","high","xhigh"], rej: ["minimal"] },
  "anthropic/claude-opus-4-8": { ok: ["low","medium","high","xhigh"], rej: [] },
  "anthropic/claude-sonnet-4-6": { ok: ["low","medium","high"], rej: [] },
  "anthropic/claude-haiku-4-5": { ok: ["low","medium","high"], rej: [] },
  "fireworks/deepseek-ai/DeepSeek-V4-Pro": { ok: ["none","low","medium","high"], rej: ["minimal"] },
  "fireworks/deepseek-ai/DeepSeek-V4-Flash": { ok: ["none","low","medium","high"], rej: ["minimal"] },
  "fireworks/zai-org/GLM-5.2": { ok: ["none","low","medium","high","max"], rej: ["minimal"] },
};

const lookup = await modelMetadataLookup(CONFIGS);
const EFFORTS = ["off", "minimal", "low", "medium", "high", "xhigh"] as const;

for (const id of MODELS) {
  const meta = lookup(id);
  const levels = meta.supportedThinkingLevels;
  // what Dari does per requested effort
  const dari: string[] = [];
  for (const eff of EFFORTS) {
    const req = { model: "dari/routing", messages: [{ role: "user", content: "x" }], reasoning_effort: eff } as unknown as ChatCompletionRequest;
    try {
      const r = effectiveReasoningForModel({ request: req, selectedModel: id, supportedLevels: levels });
      dari.push(`${eff}->${r ?? "omit"}`);
    } catch { dari.push(`${eff}->REJECT`); }
  }
  // omitted behavior
  let omitted: string;
  try {
    const r = effectiveReasoningForModel({ request: { model: "dari/routing", messages: [{ role: "user", content: "x" }] } as any, selectedModel: id, supportedLevels: levels });
    omitted = `omitted->${r ?? "omit"}`;
  } catch { omitted = "omitted->REJECT"; }
  console.log(`\n${id}`);
  console.log(`  pi-ai supportedThinkingLevels: ${JSON.stringify(levels)}`);
  console.log(`  dari mapping: ${omitted} | ${dari.join(" ")}`);
  console.log(`  live-provider: ok=${JSON.stringify(LIVE[id].ok)} rejected=${JSON.stringify(LIVE[id].rej)}`);
}
