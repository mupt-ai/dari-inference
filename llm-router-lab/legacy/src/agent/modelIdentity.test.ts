import { describe, expect, it } from "vitest";
import { modelIdentity, safeModelName, sameModel } from "./modelIdentity.js";

describe("model identity", () => {
  it("treats Fireworks aliases for the same backend model as the same model", () => {
    expect(
      sameModel(
        { provider: "fireworks", model: "deepseek-v4-pro" },
        { provider: "fireworks", model: "accounts/fireworks/models/deepseek-v4-pro" },
      ),
    ).toBe(true);
  });

  it("keeps thinking levels in model identity", () => {
    expect(sameModel({ provider: "fireworks", model: "deepseek-v4-pro" }, { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "xhigh" })).toBe(true);
    expect(sameModel({ provider: "fireworks", model: "deepseek-v4-pro" }, { provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "off" })).toBe(false);
  });

  it("uses canonical Fireworks ids for trajectory-safe names", () => {
    expect(modelIdentity({ provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" })).toBe(
      "fireworks/accounts/fireworks/models/deepseek-v4-pro:high",
    );
    expect(safeModelName({ provider: "fireworks", model: "deepseek-v4-pro", thinkingLevel: "high" })).toBe(
      "fireworks_accounts_fireworks_models_deepseek-v4-pro_high",
    );
  });
});
