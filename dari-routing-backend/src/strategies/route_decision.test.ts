import { expect, test } from "bun:test";

import { isSelectorStrategy } from "./route_decision";

test("SLM and Custom support selector-dependent execution", () => {
  expect(isSelectorStrategy("slm")).toBe(true);
  expect(isSelectorStrategy("custom")).toBe(true);
  expect(isSelectorStrategy("heuristic")).toBe(false);
});
