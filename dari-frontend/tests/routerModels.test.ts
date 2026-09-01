import { expect, test } from "bun:test";

import type { RouterModel } from "../src/lib/auth";
import {
  modelsSupportPersonalSubscriptions,
  routerStrategyLabel,
  supportedThinkingLevelsForModel,
  thinkingLevelForModel,
} from "../src/routes/routerModels";

test("uses one display label for each router strategy", () => {
  expect(routerStrategyLabel("slm")).toBe("Finetuned SLM");
  expect(routerStrategyLabel("custom")).toBe("Custom");
});

test("recognizes model owners with supported personal subscriptions", () => {
  expect(modelsSupportPersonalSubscriptions(["anthropic/claude-opus-5"])).toBe(
    true,
  );
  expect(modelsSupportPersonalSubscriptions(["openai/gpt-5.6-sol"])).toBe(true);
  expect(
    modelsSupportPersonalSubscriptions([
      "zai-org/GLM-5.3-Flash",
      "anthropic/claude-fable-5",
    ]),
  ).toBe(true);
  expect(modelsSupportPersonalSubscriptions(["zai-org/GLM-5.3"])).toBe(false);
});

test("returns only the selected model's supported thinking levels", () => {
  const model = modelWithLevels(["medium", "high", "xhigh"]);

  expect(supportedThinkingLevelsForModel(model)).toEqual([
    "medium",
    "high",
    "xhigh",
  ]);
});

test("keeps a supported level and replaces unsupported levels safely", () => {
  const reasoningModel = modelWithLevels(["medium", "high", "xhigh"]);
  const nonReasoningModel = modelWithLevels(["off"]);

  expect(thinkingLevelForModel(reasoningModel, "high")).toBe("high");
  expect(thinkingLevelForModel(reasoningModel, "off")).toBe("medium");
  expect(thinkingLevelForModel(nonReasoningModel, "medium")).toBe("off");
  expect(thinkingLevelForModel(null, "medium")).toBeNull();
});

function modelWithLevels(
  supportedThinkingLevels: RouterModel["supported_thinking_levels"],
): Pick<RouterModel, "supported_thinking_levels"> {
  return { supported_thinking_levels: supportedThinkingLevels };
}
