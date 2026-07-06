import { expect, test } from "bun:test";

import { providerForModel, requireCandidateModels } from "./model";

test("infers providers from model ids", () => {
  expect(providerForModel("openai/gpt-4.1-mini")).toBe("openai");
  expect(providerForModel("anthropic/claude-sonnet-4-6")).toBe("anthropic");
  expect(providerForModel("fireworks/deepseek-ai/DeepSeek-V4-Pro")).toBe("fireworks");
  expect(providerForModel("fireworks/deepseek-ai/DeepSeek-V4-Flash")).toBe("fireworks");
});

test("validates candidate models", () => {
  expect(requireCandidateModels(["openai/gpt-4.1-mini", "openai/gpt-4.1-mini", "fireworks/zai-org/GLM-5.2"])).toEqual([
    "openai/gpt-4.1-mini",
    "fireworks/zai-org/GLM-5.2",
  ]);
  expect(() => requireCandidateModels([])).toThrow();
  expect(() => requireCandidateModels(["bad-model"])).toThrow();
});
