import { expect, test } from "bun:test";

import { modelRouteDescription } from "../src/routes/observability/conversationModelRouteData";

test("describes the complete route independently of the loaded steps", () => {
  expect(
    modelRouteDescription(
      ["openai/gpt-5.6-sol", "openai/gpt-5.6-terra"],
      26,
    ),
  ).toBe("2 Models Used · 2 Route Segments · 26 Model Steps");
});
