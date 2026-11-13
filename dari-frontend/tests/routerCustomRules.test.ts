import { expect, test } from "bun:test";

import {
  customFormStateFromRouter,
  defaultCustomFormState,
  routerRoutingPayload,
  validateCustomForm,
} from "../src/lib/routerCustomRules";

const modelThinkingLevels = {
  "openai/gpt-4.1-mini": ["off"],
  "openai/gpt-5.5": ["low", "high"],
} as const;

const noRoles = { main: null, subagent: null };
const noPrompts = { main: null, subagent: null };

test("treats omitted and null custom thinking fields as Auto", () => {
  const state = customFormStateFromRouter({
    routing_strategy: "custom",
    custom_config: {
      rules: [
        { when: "implementation", use: "openai/gpt-4.1-mini" },
        {
          when: "planning",
          use: "openai/gpt-5.5",
          thinking_level: null,
        },
      ],
    },
  });

  expect(state.rules.map((rule) => rule.thinkingLevel)).toEqual([
    "auto",
    "auto",
  ]);
});

test("ignores stored rules on a router that routes on evals", () => {
  const state = customFormStateFromRouter({
    routing_strategy: "dari",
    custom_config: {
      rules: [{ when: "planning", use: "openai/gpt-5.5" }],
    },
  });

  expect(state.rules).toEqual([]);
});

test("routes on evals with role models when there are no instructions", () => {
  expect(
    routerRoutingPayload(
      defaultCustomFormState(),
      { main: "openai/gpt-5.5", subagent: null },
      noPrompts,
      modelThinkingLevels,
    ),
  ).toEqual({
    routing_strategy: "dari",
    role_models: { main: "openai/gpt-5.5", subagent: null },
    role_prompts: noPrompts,
  });
});

test("instructions make a router custom; Auto serializes as null", () => {
  expect(
    routerRoutingPayload(
      {
        rules: [
          {
            when: " implementation ",
            use: "openai/gpt-4.1-mini",
            thinkingLevel: "auto",
          },
          {
            when: "planning",
            use: "openai/gpt-5.5",
            thinkingLevel: "high",
          },
        ],
      },
      { main: null, subagent: "openai/gpt-4.1-mini" },
      noPrompts,
      modelThinkingLevels,
    ),
  ).toEqual({
    routing_strategy: "custom",
    custom_config: {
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
    },
    role_models: { main: null, subagent: "openai/gpt-4.1-mini" },
    role_prompts: noPrompts,
  });
});

test("clears a role pinned to a model the router no longer enables", () => {
  expect(
    routerRoutingPayload(
      defaultCustomFormState(),
      { main: "anthropic/claude-fable-5-2", subagent: "openai/gpt-5.5" },
      noPrompts,
      modelThinkingLevels,
    )?.role_models,
  ).toEqual({ main: null, subagent: "openai/gpt-5.5" });
});

test("withholds the payload while an instruction is incomplete", () => {
  expect(
    routerRoutingPayload(
      {
        rules: [{ when: "", use: "openai/gpt-5.5", thinkingLevel: "auto" }],
      },
      noRoles,
      noPrompts,
      modelThinkingLevels,
    ),
  ).toBeNull();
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
      },
      modelThinkingLevels,
    ),
  ).toBe("Every pinned instruction thinking level must be enabled for its model.");
});

test("sends trimmed role prompts and blank ones as null", () => {
  expect(
    routerRoutingPayload(
      defaultCustomFormState(),
      noRoles,
      { main: "  Delegate exploration to subagents. ", subagent: "   " },
      modelThinkingLevels,
    )?.role_prompts,
  ).toEqual({ main: "Delegate exploration to subagents.", subagent: null });
});
