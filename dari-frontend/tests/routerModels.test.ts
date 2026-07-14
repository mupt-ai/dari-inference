import { expect, test } from "bun:test";

import type { RouterModel } from "../src/lib/auth";
import {
  defaultThinkingLevelForModels,
  supportedThinkingLevelsForModel,
  thinkingLevelForModel,
} from "../src/routes/routerModels";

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

test("keeps router defaults within the selected models' enabled levels", () => {
  expect(
    defaultThinkingLevelForModels(
      {
        "openai/reasoning": ["medium", "high"],
        "openai/non-reasoning": ["off"],
      },
      "high",
    ),
  ).toBe("high");
  expect(
    defaultThinkingLevelForModels({ "openai/non-reasoning": ["off"] }, "medium"),
  ).toBe("off");
  expect(
    defaultThinkingLevelForModels({ "openai/reasoning": ["medium", "high"] }, "off"),
  ).toBe("medium");
  expect(defaultThinkingLevelForModels({}, "high")).toBe("high");
});

function modelWithLevels(
  supportedThinkingLevels: RouterModel["supported_thinking_levels"],
): Pick<RouterModel, "supported_thinking_levels"> {
  return { supported_thinking_levels: supportedThinkingLevels };
}
