import { describe, expect, it } from "vitest";

import type { SandboxNodeState } from "../agent/types.js";
import type { GrpoTurnDecision } from "./turnSelector.js";
import { leaseHistoryForTurn } from "./leaseHistory.js";

describe("lease history", () => {
  it("summarizes completed turns without exposing the serving identity", () => {
    const state = nodeState();
    const history = leaseHistoryForTurn({
      decisions: [decision()],
      messages: state.messages,
      turnIndex: 2,
    });

    expect(history).toEqual([
      {
        candidate: { model: "provider/hidden-model", thinking_level: "high" },
        requested_turns: 5,
        completed_turns: 2,
        rationale: "Action B should be enough for the edit.",
        last_agent_thought: "Run the focused test now.",
        last_tool_call: {
          name: "bash",
          arguments: { command: "bun test parser.test.ts" },
        },
        last_tool_result: [{ type: "text", text: "1 passed" }],
        tool_errors: 0,
        files_changed: null,
        tests: {
          command: "bun test parser.test.ts",
          status: "passed",
          result: [{ type: "text", text: "1 passed" }],
        },
      },
    ]);
  });

  it("keeps only the three most recent completed leases", () => {
    const decisions = [0, 1, 2, 3].map((turnIndex) =>
      decision({ turnIndex, leaseTurns: 1 }),
    );
    expect(
      leaseHistoryForTurn({ decisions, messages: nodeState().messages, turnIndex: 4 }),
    ).toHaveLength(3);
  });
});

function decision(
  overrides: Partial<GrpoTurnDecision> = {},
): GrpoTurnDecision {
  return {
    schemaVersion: 1,
    kind: "grpo_turn_decision",
    trajectoryId: "trajectory-1",
    turnIndex: 0,
    actionSeed: 1,
    sampleSeed: 2,
    action: "B",
    leaseTurns: 5,
    candidate: { model: "provider/hidden-model", reasoningEffort: "high" },
    anonymousState: {} as GrpoTurnDecision["anonymousState"],
    sample: {
      schemaVersion: 1,
      kind: "grpo_policy_sample",
      completion: '{"action":"B","turns":5}',
      reasoning: "Action B should be enough for the edit.",
      completionTokenIds: [1],
      tokenLogprobs: [-0.1],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 0,
    },
    artifactPath: "/tmp/decision.json",
    ...overrides,
  };
}

function nodeState(): SandboxNodeState {
  return {
    schemaVersion: 1,
    kind: "sandbox_node_state",
    task: { environment: "swebench_verified", taskId: "task-1" },
    depth: 2,
    createdAt: "2026-08-23T00:00:00Z",
    instructions: "You are a coding agent.",
    messages: [
      { role: "user", content: "Fix the parser.", timestamp: 1 },
      {
        role: "assistant",
        content: [
          { type: "thinking", thinking: "Edit the parser first." },
          { type: "toolCall", id: "edit-1", name: "edit", arguments: { path: "src/parser.ts" } },
        ],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "edit-1",
        toolName: "edit",
        content: [{ type: "text", text: "Done" }],
        isError: false,
        timestamp: 3,
      },
      {
        role: "assistant",
        content: [
          { type: "thinking", thinking: "Run the focused test now." },
          {
            type: "toolCall",
            id: "bash-1",
            name: "bash",
            arguments: { command: "bun test parser.test.ts" },
          },
        ],
        timestamp: 4,
      },
      {
        role: "toolResult",
        toolCallId: "bash-1",
        toolName: "bash",
        content: [{ type: "text", text: "1 passed" }],
        isError: false,
        timestamp: 5,
      },
    ],
  } as SandboxNodeState;
}
