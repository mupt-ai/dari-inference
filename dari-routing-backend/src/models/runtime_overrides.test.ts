import { expect, test } from "bun:test";

import { runtimeCompat } from "./runtime_overrides";

test("gateways drop a model's native reasoning compat but keep its model traits", () => {
  // Kimi K3's override targets Fireworks' DeepSeek-style reasoning wire format.
  expect(runtimeCompat("fireworks", undefined, "moonshotai/Kimi-K3")).toMatchObject({
    thinkingFormat: "deepseek",
    requiresReasoningContentOnAssistantMessages: true,
  });
  for (const gateway of ["openrouter", "vercel-ai-gateway"]) {
    const compat = runtimeCompat(gateway, undefined, "moonshotai/Kimi-K3") as Record<string, unknown>;
    expect(compat.thinkingFormat).toBe("openrouter");
    expect(compat).not.toHaveProperty("supportsReasoningEffort");
    expect(compat).not.toHaveProperty("requiresReasoningContentOnAssistantMessages");
    expect(runtimeCompat(gateway, undefined, "anthropic/claude-opus-5-5")).toMatchObject({
      supportsTemperature: false,
    });
  }
});
