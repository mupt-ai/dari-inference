import { describe, expect, it, vi } from "vitest";

vi.mock("@earendil-works/pi-ai", () => ({
  getProviders: () => ["fireworks", "openai", "anthropic"],
  getModels: (provider: string) => {
    if (provider === "fireworks") {
      return [
        { id: "accounts/fireworks/models/deepseek-v4-pro", name: "DeepSeek V4 Pro", provider },
        { id: "accounts/fireworks/models/deepseek-v4-flash", name: "DeepSeek V4 Flash", provider },
        { id: "accounts/fireworks/models/glm-5p2", name: "GLM 5.2", provider },
        { id: "accounts/fireworks/models/qwen3p7-plus", name: "Qwen 3.7 Plus", provider },
      ];
    }
    if (provider === "openai") {
      return [{ id: "gpt-5.5", name: "GPT-5.5", provider }];
    }
    if (provider === "anthropic") {
      return [{ id: "claude-opus-4-5", name: "Claude Opus 4.5", provider }];
    }
    return [];
  },
}));

import {
  ANTHROPIC_PROVIDER,
  FIREWORKS_PROVIDER,
  formatModelRef,
  getModelApiKey,
  OPENAI_PROVIDER,
  parseModelSpec,
  parseModelSpecs,
  routedModelRef,
  resolveModel,
} from "./modelRegistry.js";

const ENV_KEYS = [
  "FIREWORKS_API_KEY",
  "OPENAI_API_KEY",
  "ANTHROPIC_API_KEY",
  "ANTHROPIC_OAUTH_TOKEN",
  "OPENAI_CODEX_AUTH_FILE",
];

function withEnv<T>(values: Record<string, string | undefined>, fn: () => T): T {
  const previous = Object.fromEntries(ENV_KEYS.map((key) => [key, process.env[key]]));
  try {
    for (const key of ENV_KEYS) delete process.env[key];
    for (const [key, value] of Object.entries(values)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
    return fn();
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
}

describe("model spec parsing", () => {
  it("parses supported provider/model specs", () => {
    expect(parseModelSpec("fireworks/deepseek-v4-pro")).toEqual({
      provider: FIREWORKS_PROVIDER,
      model: "deepseek-v4-pro",
    });
    expect(parseModelSpec("openai/gpt-5.5")).toEqual({ provider: OPENAI_PROVIDER, model: "gpt-5.5" });
    expect(parseModelSpec("anthropic/claude-opus-4-5")).toEqual({ provider: ANTHROPIC_PROVIDER, model: "claude-opus-4-5" });
  });

  it("keeps slashes inside Fireworks model ids after the provider", () => {
    expect(parseModelSpec("fireworks/accounts/fireworks/models/deepseek-v4-pro")).toEqual({
      provider: FIREWORKS_PROVIDER,
      model: "accounts/fireworks/models/deepseek-v4-pro",
    });
  });

  it("names routed models from any provider namespace", () => {
    expect(routedModelRef("moonshotai/Kimi-K3", "high")).toEqual({
      provider: "moonshotai",
      model: "Kimi-K3",
      thinkingLevel: "high",
    });
    expect(() => routedModelRef("Kimi-K3", "high")).toThrow("provider/<model>");
    expect(() => routedModelRef("moonshotai/Kimi-K3", "turbo")).toThrow("unknown reasoning effort");
  });

  it("parses provider:model specs", () => {
    expect(parseModelSpec("fireworks:glm-5p2")).toEqual({ provider: FIREWORKS_PROVIDER, model: "glm-5p2" });
    expect(parseModelSpec("openai:gpt-5.5")).toEqual({ provider: OPENAI_PROVIDER, model: "gpt-5.5" });
  });

  it("parses optional thinking-level suffixes", () => {
    expect(parseModelSpec("fireworks/deepseek-v4-pro:xhigh")).toEqual({
      provider: FIREWORKS_PROVIDER,
      model: "deepseek-v4-pro",
      thinkingLevel: "xhigh",
    });
    expect(parseModelSpec("openai/gpt-5.5:off")).toEqual({ provider: OPENAI_PROVIDER, model: "gpt-5.5", thinkingLevel: "off" });
    expect(parseModelSpec("anthropic/claude-opus-4-5:medium")).toEqual({
      provider: ANTHROPIC_PROVIDER,
      model: "claude-opus-4-5",
      thinkingLevel: "medium",
    });
    expect(parseModelSpec("openai/gpt-5.6-sol:max")).toEqual({
      provider: OPENAI_PROVIDER,
      model: "gpt-5.6-sol",
      thinkingLevel: "max",
    });
  });

  it("preserves model-id colons that are not thinking suffixes", () => {
    expect(parseModelSpec("fireworks/custom-model:0")).toEqual({ provider: FIREWORKS_PROVIDER, model: "custom-model:0" });
  });

  it("parses comma-separated models and drops empty entries", () => {
    expect(parseModelSpecs("fireworks/deepseek-v4-pro, openai/gpt-5.5:high, , anthropic/claude-opus-4-5")).toEqual([
      { provider: FIREWORKS_PROVIDER, model: "deepseek-v4-pro" },
      { provider: OPENAI_PROVIDER, model: "gpt-5.5", thinkingLevel: "high" },
      { provider: ANTHROPIC_PROVIDER, model: "claude-opus-4-5" },
    ]);
  });

  it("rejects empty, malformed, unsupported-provider, and endpoint-suffixed specs", () => {
    expect(() => parseModelSpec(" ")).toThrow("Empty model spec");
    expect(() => parseModelSpec("deepseek-v4-pro")).toThrow("provider/<model>");
    expect(() => parseModelSpec("/model")).toThrow("both provider and model");
    expect(() => parseModelSpec("fireworks/")).toThrow("both provider and model");
    expect(() => parseModelSpec("other/model")).toThrow("Unsupported model provider other");
    expect(() => parseModelSpec("fireworks/deepseek-v4-pro@https://example.com/v1")).toThrow("do not support endpoint suffixes");
  });
});

describe("model lookup", () => {
  it("formats refs", () => {
    expect(formatModelRef({ provider: FIREWORKS_PROVIDER, model: "deepseek-v4-pro" })).toBe("fireworks/deepseek-v4-pro");
    expect(formatModelRef({ provider: OPENAI_PROVIDER, model: "gpt-5.5", thinkingLevel: "xhigh" })).toBe("openai/gpt-5.5:xhigh");
  });

  it("resolves Fireworks shorthand aliases to pi-ai model ids", () => {
    expect(resolveModel({ provider: FIREWORKS_PROVIDER, model: "deepseek-v4-pro" })).toEqual({
      id: "accounts/fireworks/models/deepseek-v4-pro",
      name: "DeepSeek V4 Pro",
      provider: FIREWORKS_PROVIDER,
    });
    expect(resolveModel({ provider: FIREWORKS_PROVIDER, model: "glm-5.2" })).toMatchObject({
      id: "accounts/fireworks/models/glm-5p2",
    });
    expect(resolveModel({ provider: FIREWORKS_PROVIDER, model: "zai-org/GLM-5.2", thinkingLevel: "high" })).toMatchObject({
      id: "accounts/fireworks/models/glm-5p2",
    });
  });

  it("resolves exact native provider model ids", () => {
    expect(resolveModel({ provider: FIREWORKS_PROVIDER, model: "accounts/fireworks/models/qwen3p7-plus" })).toMatchObject({
      id: "accounts/fireworks/models/qwen3p7-plus",
    });
    expect(resolveModel({ provider: OPENAI_PROVIDER, model: "gpt-5.5" })).toMatchObject({ id: "gpt-5.5" });
    expect(resolveModel({ provider: ANTHROPIC_PROVIDER, model: "claude-opus-4-5" })).toMatchObject({ id: "claude-opus-4-5" });
  });

  it("resolves production models released ahead of the bundled pi-ai catalog", () => {
    expect(resolveModel({ provider: OPENAI_PROVIDER, model: "gpt-5.6-sol", thinkingLevel: "max" })).toMatchObject({
      id: "gpt-5.6-sol",
      api: "openai-responses",
      contextWindow: 1_050_000,
      thinkingLevelMap: { off: "none", max: "max" },
      cost: { input: 4, output: 20, cacheRead: 0.4, cacheWrite: 5 },
    });
  });

  it("rejects unsupported model refs", () => {
    expect(() => resolveModel({ provider: "other", model: "model" })).toThrow("Unsupported model provider other");
  });

  it("rejects unknown model refs", () => {
    expect(() => resolveModel({ provider: FIREWORKS_PROVIDER, model: "missing" })).toThrow("Unknown fireworks model fireworks/missing");
    expect(() => resolveModel({ provider: OPENAI_PROVIDER, model: "missing" })).toThrow("Unknown openai model openai/missing");
  });

  it("rejects endpoint-suffixed refs", () => {
    expect(() => resolveModel({ provider: FIREWORKS_PROVIDER, model: "deepseek-v4-pro", api: "https://example.com/v1" } as any)).toThrow(
      "do not support endpoint suffixes",
    );
  });

  it("reads native provider API keys", () => {
    withEnv({ FIREWORKS_API_KEY: "fw-test", OPENAI_API_KEY: "oai-test", ANTHROPIC_API_KEY: "claude-test" }, () => {
      expect(getModelApiKey(FIREWORKS_PROVIDER)).toBe("fw-test");
      expect(getModelApiKey(OPENAI_PROVIDER)).toBe("oai-test");
      expect(getModelApiKey(ANTHROPIC_PROVIDER)).toBe("claude-test");
      expect(getModelApiKey("other")).toBeUndefined();
    });
  });

  it("prefers Anthropic OAuth tokens over API keys", () => {
    withEnv({ ANTHROPIC_API_KEY: "claude-api", ANTHROPIC_OAUTH_TOKEN: "claude-oauth" }, () => {
      expect(getModelApiKey(ANTHROPIC_PROVIDER)).toBe("claude-oauth");
    });
  });

  it("serves gpt-5.6 executors through Codex only when the auth file is set", () => {
    withEnv({}, () => {
      const platform = resolveModel({ provider: OPENAI_PROVIDER, model: "gpt-5.6-sol" });
      expect(platform.api).toBe("openai-responses");
    });
    withEnv({ OPENAI_CODEX_AUTH_FILE: "/tmp/auth.json" }, () => {
      for (const id of ["gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"]) {
        const codex = resolveModel({ provider: OPENAI_PROVIDER, model: id });
        expect(codex.api).toBe("openai-codex-responses");
        expect(codex.provider).toBe("openai-codex");
        expect(codex.baseUrl).toBe("https://chatgpt.com/backend-api");
        if (id === "gpt-5.6-sol") {
          expect(codex.cost).toEqual({ input: 4, output: 20, cacheRead: 0.4, cacheWrite: 5 });
        }
      }
      // Non-codex OpenAI models keep the platform path even in codex mode.
      const other = resolveModel({ provider: OPENAI_PROVIDER, model: "gpt-5.5" });
      expect(other.api).not.toBe("openai-codex-responses");
    });
  });
});
