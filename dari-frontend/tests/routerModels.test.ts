import { expect, test } from "bun:test";

import type { RouterModel } from "../src/lib/auth";
import {
  routerStrategyLabel,
  supportedThinkingLevelsForModel,
  thinkingLevelForModel,
} from "../src/routes/routerModels";

test("uses one display label for each router strategy", () => {
  expect(routerStrategyLabel("slm")).toBe("Finetuned SLM");
  expect(routerStrategyLabel("custom")).toBe("Custom");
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
