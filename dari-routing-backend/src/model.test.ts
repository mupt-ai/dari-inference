import { expect, test } from "bun:test";

import { providerForModel, requireCandidateModels } from "./model";

test("infers providers from model ids", () => {
  expect(providerForModel("openai/gpt-4.1-mini")).toBe("openai");
  expect(providerForModel("anthropic/claude-sonnet-4-6")).toBe("anthropic");
  expect(providerForModel("baseten/deepseek-ai/DeepSeek-V4-Pro")).toBe("baseten");
  expect(providerForModel("baseten/moonshotai/Kimi-K2.7-Code")).toBe("baseten");
  expect(providerForModel("fireworks/glm-5p2")).toBe("fireworks");
});

test("validates candidate models", () => {
  expect(requireCandidateModels(["openai/gpt-4.1-mini", "openai/gpt-4.1-mini", "fireworks/glm-5p2"])).toEqual([
    "openai/gpt-4.1-mini",
    "fireworks/glm-5p2",
  ]);
  expect(() => requireCandidateModels([])).toThrow();
  expect(() => requireCandidateModels(["bad-model"])).toThrow();
});
