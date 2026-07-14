import { expect, test } from "bun:test";

import {
  buildCustomConfig,
  customFormStateFromConfig,
  validateCustomForm,
} from "../src/lib/routerCustomRules";

const modelThinkingLevels = {
  "openai/gpt-4.1-mini": ["off"],
  "openai/gpt-5.5": ["low", "high"],
} as const;

test("treats omitted and null custom thinking fields as Auto", () => {
  const state = customFormStateFromConfig({
    rules: [
      { when: "implementation", use: "openai/gpt-4.1-mini" },
      {
        when: "planning",
        use: "openai/gpt-5.5",
        thinking_level: null,
      },
    ],
    default: "openai/gpt-5.5",
  });

  expect(state.rules.map((rule) => rule.thinkingLevel)).toEqual([
    "auto",
    "auto",
  ]);
  expect(state.defaultThinkingLevel).toBe("auto");
});

test("serializes Auto as null and preserves explicit pair pins", () => {
  const config = buildCustomConfig(
    {
      rules: [
        {
          when: "implementation",
          use: "openai/gpt-4.1-mini",
          thinkingLevel: "auto",
        },
        {
          when: "planning",
          use: "openai/gpt-5.5",
          thinkingLevel: "high",
        },
      ],
      defaultModel: "openai/gpt-5.5",
      defaultThinkingLevel: "auto",
    },
    modelThinkingLevels,
  );

  expect(config).toEqual({
    rules: [
      {
        when: "implementation",
        use: "openai/gpt-4.1-mini",
        thinking_level: null,
      },
      {
        when: "planning",
        use: "openai/gpt-5.5",
        thinking_level: "high",
      },
    ],
    default: "openai/gpt-5.5",
    default_thinking_level: null,
  });
});

test("rejects pair pins that are not enabled for their model", () => {
  expect(
    validateCustomForm(
      {
        rules: [
          {
            when: "implementation",
            use: "openai/gpt-4.1-mini",
            thinkingLevel: "high",
          },
        ],
        defaultModel: "",
        defaultThinkingLevel: "auto",
      },
      modelThinkingLevels,
    ),
  ).toBe("Every pinned rule thinking level must be enabled for its model.");
});
