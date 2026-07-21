import { expect, test } from "bun:test";

import {
  anthropicMinCacheTokens,
  isAnthropicFamily,
  openAiCachedPrefixTokens,
} from "../src/cache_behavior.js";

test("classifies anthropic family for direct Anthropic only", () => {
  expect(isAnthropicFamily("anthropic/claude-sonnet-4-6")).toBe(true);
  expect(isAnthropicFamily("fireworks/deepseek-ai/DeepSeek-V4-Pro")).toBe(false);
  expect(isAnthropicFamily("openai/gpt-5.2")).toBe(false);
  expect(isAnthropicFamily("fireworks/zai-org/GLM-5.2")).toBe(false);

  expect(isAnthropicFamily("Anthropic/claude-sonnet-4-6")).toBe(true);
  expect(isAnthropicFamily("ANTHROPIC/claude-sonnet-4-6")).toBe(true);
  expect(isAnthropicFamily("anthropic-proxy/claude")).toBe(false);
  expect(isAnthropicFamily("claude-sonnet-4-6")).toBe(false);
});

test("tracks provider-specific cache token minimums", () => {
  expect(anthropicMinCacheTokens("anthropic/claude-fable-5")).toBe(512);
  expect(anthropicMinCacheTokens("anthropic/claude-sonnet-4-6")).toBe(1024);
  expect(anthropicMinCacheTokens("anthropic/claude-opus-4.7")).toBe(2048);
  expect(anthropicMinCacheTokens("anthropic/claude-opus-4-6")).toBe(4096);
  expect(openAiCachedPrefixTokens(1023)).toBe(0);
  expect(openAiCachedPrefixTokens(1024)).toBe(1024);
  expect(openAiCachedPrefixTokens(2006)).toBe(1920);
});
