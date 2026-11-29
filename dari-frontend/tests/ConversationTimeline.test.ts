import { expect, test } from "bun:test";

import type { RoutingConversationStep } from "../src/lib/routingConversations";
import {
  decisionSourceChipDetails,
  selectorThinking,
  selectorThinkingAvailable,
} from "../src/routes/observability/selectorDecisionPresentation";
import {
  conversationStepRouteMetadata,
  routeChangeLabel,
} from "../src/routes/observability/conversationStepMetadata";
import { groupConversationTimelineSteps } from "../src/routes/observability/conversationTimelineGrouping";

const metadata = {
  selected_model: "openai/gpt-5.6-luna",
  selected_reasoning_effort: "medium" as const,
  selected_provider: "openai-codex",
  received_at: "2026-08-26T12:43:00-07:00",
};

test("shows the selected thinking level with route metadata separators", () => {
  expect(conversationStepRouteMetadata(metadata)).toStartWith(
    "openai/gpt-5.6-luna · Medium · openai-codex ·",
  );
});

test("omits unavailable thinking levels without leaving an extra separator", () => {
  const formatted = conversationStepRouteMetadata({
    ...metadata,
    selected_reasoning_effort: null,
  });

  expect(formatted).toStartWith("openai/gpt-5.6-luna · openai-codex ·");
  expect(formatted).not.toContain("openai/gpt-5.6-luna  ·");
});

test("shows the recorded failure instead of blaming the selector when no model was selected", () => {
  expect(conversationStepRouteMetadata({
    ...metadata,
    selected_model: null,
    selected_reasoning_effort: null,
    selected_provider: null,
    error_message: "Your personal subscription is unavailable for every model on this router.",
  })).toStartWith("Your personal subscription is unavailable for every model on this router. ·");
  expect(conversationStepRouteMetadata({
    ...metadata,
    selected_model: null,
    selected_reasoning_effort: null,
    selected_provider: null,
  })).toStartWith("No Model Selected ·");
});

test("labels a single-candidate bypass as auto-selected without selector thinking", () => {
  const step = {
    decision_source: "speculative_selector",
    selector_policy_bypassed: true,
    selector_output_url: "/selector-output",
  };

  expect(decisionSourceChipDetails(step)).toEqual({
    label: "Auto-Selected",
    title:
      "Only one compatible model and thinking level was available; the policy was not run.",
  });
  expect(selectorThinkingAvailable(step)).toBe(false);
});

test("keeps the decision label and thinking control for a policy run", () => {
  const step = {
    decision_source: "speculative_selector",
    selector_policy_bypassed: false,
    selector_output_url: "/selector-output",
  };

  expect(decisionSourceChipDetails(step)?.label).toBe("Decided");
  expect(selectorThinkingAvailable(step)).toBe(true);
});

test("reads the thinking trace from the policy's literal completion", () => {
  expect(
    selectorThinking('<think>\nLong refactor; keep the cache.</think></think>{"action":"A","turns":20}'),
  ).toBe("Long refactor; keep the cache.");
  expect(selectorThinking('{"action":"A","turns":20}')).toBeNull();
});

test("reads the thinking trace a local gateway stores from the Auto Router API", () => {
  expect(
    selectorThinking(
      JSON.stringify({
        selected_model: "openai/gpt-5.6-luna",
        reasoning_effort: "medium",
        reason: "Long refactor; keep the cache.",
        lease_turns_remaining: 19,
        thinking: "\nLong refactor; keep the cache.\n",
      }),
    ),
  ).toBe("Long refactor; keep the cache.");
  expect(
    selectorThinking(
      JSON.stringify({
        selected_model: "openai/gpt-5.6-luna",
        reasoning_effort: "medium",
        reason: "Policy selected Action A.",
      }),
    ),
  ).toBeNull();
});

test("reads the thinking trace of the deciding attempt after rejected outputs", () => {
  expect(
    selectorThinking(
      JSON.stringify({
        schema_version: 1,
        kind: "selector_output_attempts",
        attempts: [
          { outcome: "rejected", output_text: "<think>First try.</think>{}" },
          {
            outcome: "accepted",
            output_text: '<think>Second try.</think>{"action":"B"}',
          },
        ],
      }),
    ),
  ).toBe("Second try.");
});

test("labels a session pin hold as pinned", () => {
  expect(
    decisionSourceChipDetails({
      decision_source: "session_pin",
      selector_policy_bypassed: false,
    })?.label,
  ).toBe("Pinned");
});

test("labels a role-pinned step as a role rule", () => {
  expect(
    decisionSourceChipDetails({
      decision_source: "role_model",
      selector_policy_bypassed: false,
    })?.label,
  ).toBe("Role Rule");
});

test("preserves global step indexes for a partial conversation page", () => {
  const allSteps = conversationSteps(31);
  const entries = groupConversationTimelineSteps(allSteps.slice(-25), 31);

  expect(entries).toHaveLength(1);
  expect(entries[0]?.kind).toBe("continuations");
  if (entries[0]?.kind !== "continuations") return;
  expect(entries[0].items).toHaveLength(25);
  expect(entries[0].items[0]?.index).toBe(6);
  expect(entries[0].items.at(-1)?.index).toBe(30);
});

test("joins the complete continuation run after older steps load", () => {
  const entries = groupConversationTimelineSteps(conversationSteps(31), 31);

  expect(entries).toHaveLength(2);
  expect(entries[0]?.kind).toBe("step");
  expect(entries[1]?.kind).toBe("continuations");
  if (entries[1]?.kind !== "continuations") return;
  expect(entries[1].items).toHaveLength(30);
});

test("leaves a single tool continuation as a normal timeline row", () => {
  const steps = [
    conversationStep(0, "user_message"),
    conversationStep(1, "tool_continuation"),
    conversationStep(2, "user_message"),
  ];

  expect(groupConversationTimelineSteps(steps, 3).map(({ kind }) => kind))
    .toEqual(["step", "step", "step"]);
});

test("leaves two tool continuations as normal timeline rows", () => {
  const steps = [
    conversationStep(0, "user_message"),
    conversationStep(1, "tool_continuation"),
    conversationStep(2, "tool_continuation"),
    conversationStep(3, "user_message"),
  ];

  expect(groupConversationTimelineSteps(steps, 4).map(({ kind }) => kind))
    .toEqual(["step", "step", "step", "step"]);
});

test("groups three or more consecutive tool continuations", () => {
  const steps = [
    conversationStep(0, "user_message"),
    conversationStep(1, "tool_continuation"),
    conversationStep(2, "tool_continuation"),
    conversationStep(3, "tool_continuation"),
    conversationStep(4, "user_message"),
  ];
  const entries = groupConversationTimelineSteps(steps, 5);

  expect(entries.map(({ kind }) => kind)).toEqual([
    "step",
    "continuations",
    "step",
  ]);
  if (entries[1]?.kind !== "continuations") return;
  expect(entries[1].items).toHaveLength(3);
});

function conversationSteps(count: number): RoutingConversationStep[] {
  return Array.from({ length: count }, (_, index) =>
    conversationStep(index, index === 0 ? "user_message" : "tool_continuation"),
  );
}

function conversationStep(
  index: number,
  requestKind: "user_message" | "tool_continuation",
): RoutingConversationStep {
  return {
    id: `request-${index}`,
    request_kind: requestKind,
    selected_model: "openai/gpt-5.6-sol",
    status: "completed",
  } as RoutingConversationStep;
}

test("flags model switches and thinking-level-only changes separately", () => {
  expect(
    routeChangeLabel(metadata, {
      ...metadata,
      selected_model: "openai/gpt-5.6-sol",
    }),
  ).toBe("Model Switched");
  expect(
    routeChangeLabel(metadata, {
      ...metadata,
      selected_reasoning_effort: "xhigh",
    }),
  ).toBe("Thinking Level Changed");
  expect(routeChangeLabel(metadata, metadata)).toBeNull();
  expect(
    routeChangeLabel(metadata, { ...metadata, selected_reasoning_effort: null }),
  ).toBeNull();
  expect(routeChangeLabel(undefined, metadata)).toBeNull();
});
