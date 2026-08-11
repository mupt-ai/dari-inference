import { expect, test } from "bun:test";

import { leasedRoutingDecision } from "./routing_lease.js";
import type {
  ChatMessage,
  PreviousDecision,
  ReasoningEffort,
} from "@mupt-ai/dari-router/policy-engine";

function msg(role: string): ChatMessage {
  return { role, content: "test" };
}

const DEFAULT_EFFORT: ReasoningEffort = "off";

function prev(overrides?: Partial<PreviousDecision>): PreviousDecision {
  return {
    model: overrides?.model ?? "openai/gpt-4.1-mini",
    reasoningEffort: overrides?.reasoningEffort ?? DEFAULT_EFFORT,
    reason: overrides?.reason ?? "prior turn",
  };
}

test("leasedRoutingDecision returns null for custom strategy", () => {
  expect(
    leasedRoutingDecision({
      strategy: "custom",
      messages: [msg("user"), msg("assistant")],
      previousDecision: prev(),
    }),
  ).toBeNull();
});

test("leasedRoutingDecision returns null without a previous decision", () => {
  expect(
    leasedRoutingDecision({
      strategy: "slm",
      messages: [msg("user")],
    }),
  ).toBeNull();
});

test("leasedRoutingDecision returns null on every 10th completed turn (lease boundary)", () => {
  const assistants = Array.from({ length: 20 }, () => msg("assistant"));
  for (const count of [0, 10]) {
    expect(
      leasedRoutingDecision({
        strategy: "slm",
        messages: [msg("system"), ...assistants.slice(0, count)],
        previousDecision: prev(),
      }),
    ).toBeNull();
  }
});

test("leasedRoutingDecision returns the previous model on intervening turns", () => {
  const assistants = Array.from({ length: 19 }, () => msg("assistant"));
  for (const count of [1, 5, 9, 11, 15, 19]) {
    const result = leasedRoutingDecision({
      strategy: "slm",
      messages: [msg("system"), ...assistants.slice(0, count)],
      previousDecision: prev(),
    });
    expect(result).not.toBeNull();
    expect(result!.decision.selectedModel).toBe("openai/gpt-4.1-mini");
    expect(result!.decision.reasoningEffort).toBe("off");
    expect(result!.completedTurns).toBe(count);
    expect(result!.turnInLease).toBe((count % 10) + 1);
  }
});

test("leasedRoutingDecision preserves the previous decision's reason", () => {
  const result = leasedRoutingDecision({
    strategy: "slm",
    messages: [msg("user"), msg("assistant")],
    previousDecision: prev({ reason: "staying warm" }),
  });
  expect(result!.decision.reason).toBe("staying warm");
});

test("leasedRoutingDecision fills in a lease reason when the previous decision has none", () => {
  const result = leasedRoutingDecision({
    strategy: "slm",
    messages: [msg("user"), msg("assistant")],
    previousDecision: { model: "m", reasoningEffort: "off" as const, reason: "" },
  });
  expect(result!.decision.reason).toContain("Continuing");
  expect(result!.decision.reason).toContain("10-turn");
});

test("leasedRoutingDecision ignores tool messages when counting assistant turns", () => {
  const result = leasedRoutingDecision({
    strategy: "slm",
    messages: [msg("user"), msg("assistant"), msg("tool"), msg("tool"), msg("user")],
    previousDecision: prev(),
  });
  expect(result).not.toBeNull();
});

test("leasedRoutingDecision reports turnInLease counting from 1", () => {
  const result = leasedRoutingDecision({
    strategy: "slm",
    messages: Array.from({ length: 4 }, () => msg("assistant")),
    previousDecision: prev(),
  });
  expect(result!.completedTurns).toBe(4);
  expect(result!.turnInLease).toBe(5);
});
