import { expect, test } from "bun:test";

import { providerForModel, requireCandidateModels } from "./model";

test("infers providers from model ids", () => {
  expect(providerForModel("openai/gpt-4.1-mini")).toBe("openai");
  expect(providerForModel("anthropic/claude-sonnet-4-6")).toBe("anthropic");
  expect(providerForModel("openrouter/openai/gpt-4o-mini")).toBe("openrouter");
});

test("validates candidate models", () => {
  expect(requireCandidateModels(["openai/gpt-4.1-mini", "openai/gpt-4.1-mini"])).toEqual(["openai/gpt-4.1-mini"]);
  expect(() => requireCandidateModels([])).toThrow();
  expect(() => requireCandidateModels(["bad-model"])).toThrow();
});
