import { expect, test } from "bun:test";

import {
  addableOverrideModels,
  addOutputTokenOverrideRow,
  OUTPUT_TOKEN_OVERRIDE_MAX,
  outputTokenOverridesEqual,
  prunedOutputTokenOverrides,
  removeOutputTokenOverrideRow,
  setOutputTokenOverride,
} from "../src/lib/routerOutputTokenOverrides";

test("setOutputTokenOverride stores parsed positive integers", () => {
  const next = setOutputTokenOverride({}, "openai/gpt-5.5", "high", " 450 ");
  expect(next).toEqual({ "openai/gpt-5.5": { high: 450 } });
});

test("setOutputTokenOverride clears the cell on empty or zero input", () => {
  const value = { "openai/gpt-5.5": { high: 450, off: 90 } };
  expect(setOutputTokenOverride(value, "openai/gpt-5.5", "high", "")).toEqual({
    "openai/gpt-5.5": { off: 90 },
  });
  expect(setOutputTokenOverride(value, "openai/gpt-5.5", "high", "0")).toEqual({
    "openai/gpt-5.5": { off: 90 },
  });
});

test("setOutputTokenOverride keeps an emptied row so the table row survives", () => {
  const next = setOutputTokenOverride(
    { "openai/gpt-5.5": { high: 450 } },
    "openai/gpt-5.5",
    "high",
    "",
  );
  expect(next).toEqual({ "openai/gpt-5.5": {} });
});

test("setOutputTokenOverride ignores non-numeric input", () => {
  const value = { "openai/gpt-5.5": { high: 450 } };
  expect(setOutputTokenOverride(value, "openai/gpt-5.5", "high", "abc")).toBe(
    value,
  );
  expect(setOutputTokenOverride(value, "openai/gpt-5.5", "high", "4.5")).toBe(
    value,
  );
  expect(setOutputTokenOverride(value, "openai/gpt-5.5", "high", "-3")).toBe(
    value,
  );
});

test("setOutputTokenOverride clamps to the maximum", () => {
  const next = setOutputTokenOverride(
    {},
    "openai/gpt-5.5",
    "high",
    String(OUTPUT_TOKEN_OVERRIDE_MAX * 10),
  );
  expect(next["openai/gpt-5.5"]?.high).toBe(OUTPUT_TOKEN_OVERRIDE_MAX);
});

test("add and remove rows are idempotent and non-mutating", () => {
  const empty = {};
  const added = addOutputTokenOverrideRow(empty, "openai/gpt-5.5");
  expect(added).toEqual({ "openai/gpt-5.5": {} });
  expect(empty).toEqual({});
  expect(addOutputTokenOverrideRow(added, "openai/gpt-5.5")).toBe(added);

  const removed = removeOutputTokenOverrideRow(added, "openai/gpt-5.5");
  expect(removed).toEqual({});
  expect(removeOutputTokenOverrideRow(removed, "openai/gpt-5.5")).toBe(removed);
});

test("prunedOutputTokenOverrides drops disabled models, levels, and empty rows", () => {
  expect(
    prunedOutputTokenOverrides(
      {
        "openai/gpt-5.5": { high: 450, off: 90 },
        "anthropic/claude-sonnet-5": {},
        "fireworks/removed-model": { high: 300 },
      },
      ["openai/gpt-5.5", "anthropic/claude-sonnet-5"],
      {
        "openai/gpt-5.5": ["high"],
        "anthropic/claude-sonnet-5": ["medium", "high"],
      },
    ),
  ).toEqual({ "openai/gpt-5.5": { high: 450 } });
});

test("prunedOutputTokenOverrides drops non-positive and oversized values", () => {
  expect(
    prunedOutputTokenOverrides(
      {
        "openai/gpt-5.5": {
          off: 0,
          high: OUTPUT_TOKEN_OVERRIDE_MAX + 1,
          max: 800,
        },
      },
      ["openai/gpt-5.5"],
      { "openai/gpt-5.5": ["off", "high", "max"] },
    ),
  ).toEqual({ "openai/gpt-5.5": { max: 800 } });
});

test("outputTokenOverridesEqual compares by value", () => {
  expect(
    outputTokenOverridesEqual(
      { "openai/gpt-5.5": { high: 450 } },
      { "openai/gpt-5.5": { high: 450 } },
    ),
  ).toBe(true);
  expect(
    outputTokenOverridesEqual(
      { "openai/gpt-5.5": { high: 450 } },
      { "openai/gpt-5.5": { high: 451 } },
    ),
  ).toBe(false);
  expect(
    outputTokenOverridesEqual({ "openai/gpt-5.5": { high: 450 } }, {}),
  ).toBe(false);
  expect(
    outputTokenOverridesEqual(
      { "openai/gpt-5.5": {} },
      { "openai/gpt-5.5": { high: 450 } },
    ),
  ).toBe(false);
  expect(outputTokenOverridesEqual({}, {})).toBe(true);
});

test("addableOverrideModels lists enabled models without a row", () => {
  expect(
    addableOverrideModels(
      ["openai/gpt-5.5", "anthropic/claude-sonnet-5"],
      { "openai/gpt-5.5": { high: 450 } },
    ),
  ).toEqual(["anthropic/claude-sonnet-5"]);
});
