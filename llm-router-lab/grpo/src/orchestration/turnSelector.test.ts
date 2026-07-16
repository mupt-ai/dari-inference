import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { createRootNodeState } from "../agent/nodeState.js";
import type { GrpoPolicyClient } from "./policyClient.js";
import { GrpoTrajectoryTurnSelector, type GrpoTurnDecision } from "./turnSelector.js";

const roots: string[] = [];

afterEach(async () => {
  await Promise.all(roots.splice(0).map(async (root) => await rm(root, { recursive: true, force: true })));
});

function productionState() {
  const candidates = [
    { model: "fireworks/deepseek-v4-flash", reasoningEffort: "high" },
    { model: "fireworks/deepseek-v4-pro", reasoningEffort: "high" },
  ];
  return {
    routing: { candidates },
    selectorInput: {
      candidate_pairs: candidates.map((candidate) => ({
        model: candidate.model,
        thinking_level: candidate.reasoningEffort,
      })),
      imported_evals: [],
      previous_decision: null,
      cost_estimates: candidates.map((candidate, index) => ({
        model: candidate.model,
        reasoning_effort: candidate.reasoningEffort,
        pricing_known: true,
        fixed_turn_cost_estimate: { total_cost_usd: index + 1 },
      })),
      messages: [],
    },
    selectorSystemPrompt: "production selector",
  };
}

describe("GRPO trajectory turn selector", () => {
  it("shares action permutations but uses distinct trajectory sampling seeds", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const experiment = {
      publicEvalCatalog: [],
      sourceRoutingStrategy: "slm",
      buildRoutingState: vi.fn(async () => productionState()),
    };
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1, 2, 3],
      tokenLogprobs: [-0.1, -0.2, -0.3],
      policyVersion: 0,
    }));
    const policyClient = { sample } as unknown as GrpoPolicyClient;
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const first = new GrpoTrajectoryTurnSelector({
      experiment,
      evals: [],
      policyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const second = new GrpoTrajectoryTurnSelector({
      experiment,
      evals: [],
      policyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-2",
      artifactsRoot: root,
    });

    const firstModel = await first.modelForTurn(0, state);
    const secondModel = await second.modelForTurn(0, state);

    expect(firstModel).toEqual(secondModel);
    expect(first.decisions[0]?.actionSeed).toBe(second.decisions[0]?.actionSeed);
    expect(first.decisions[0]?.sampleSeed).not.toBe(second.decisions[0]?.sampleSeed);
    expect(first.expectedPolicyVersion()).toBe(0);
    expect(experiment.buildRoutingState).toHaveBeenCalledTimes(2);
    const artifact = JSON.parse(
      await readFile(
        join(root, "trajectory-1", "turn-001", "routing-decision.json"),
        "utf8",
      ),
    );
    expect(artifact).toMatchObject({
      kind: "grpo_turn_decision",
      trajectoryId: "trajectory-1",
      action: "A",
      sample: { policyVersion: 0 },
    });
  });

  it("rejects a policy update in the middle of a trajectory", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    let policyVersion = 0;
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "slm",
        buildRoutingState: async () => productionState(),
      },
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          policyVersion: policyVersion++,
        }),
      } as unknown as GrpoPolicyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await selector.modelForTurn(0, state);
    await expect(selector.modelForTurn(1, state)).rejects.toThrow("policy changed within trajectory");
  });

  it("passes the prior routed candidate into production state on later turns", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const buildRoutingState = vi.fn(async () => productionState());
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "slm",
        buildRoutingState,
      },
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          policyVersion: 0,
        }),
      } as unknown as GrpoPolicyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await selector.modelForTurn(0, state);
    await selector.modelForTurn(1, state);

    expect(buildRoutingState).toHaveBeenNthCalledWith(
      1,
      expect.not.objectContaining({ previousDecision: expect.anything() }),
    );
    expect(buildRoutingState).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({
        previousDecision: {
          model: selector.decisions[0]?.candidate.model,
          reasoningEffort: selector.decisions[0]?.candidate.reasoningEffort,
          reason: "",
        },
      }),
    );
  });

  it("hydrates recorded decisions at one policy version for a partial-group resume", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1],
      tokenLogprobs: [-0.2],
      policyVersion: 3,
    }));
    const original = new GrpoTrajectoryTurnSelector({
      experiment: {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "slm",
        buildRoutingState: async () => productionState(),
      },
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    await original.modelForTurn(0, state);

    const resumed = new GrpoTrajectoryTurnSelector({
      experiment: {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "slm",
        buildRoutingState: async () => productionState(),
      },
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      existingDecisions: original.decisions,
    });

    expect(resumed.expectedPolicyVersion()).toBe(3);
    await expect(resumed.modelForTurn(1, state)).resolves.toBeDefined();
    expect(resumed.decisions).toHaveLength(2);
  });

  it("rejects corrupt resume decisions and missing policy history", () => {
    const common = {
      experiment: {
        publicEvalCatalog: [],
        sourceRoutingStrategy: "slm",
        buildRoutingState: async () => productionState(),
      },
      evals: [],
      policyClient: {} as GrpoPolicyClient,
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: "/tmp/grpo-selector-test",
    };
    const empty = new GrpoTrajectoryTurnSelector(common);
    expect(() => empty.expectedPolicyVersion()).toThrow("has no policy decisions");

    const decision = {
      schemaVersion: 1,
      kind: "grpo_turn_decision",
      trajectoryId: "trajectory-1",
      turnIndex: 0,
      actionSeed: 1,
      sampleSeed: 2,
      action: "A",
      candidate: { model: "fireworks/model", reasoningEffort: "low" },
      anonymousState: {},
      sample: { policyVersion: 1 },
      artifactPath: "/tmp/decision",
    } as unknown as GrpoTurnDecision;
    expect(
      () =>
        new GrpoTrajectoryTurnSelector({
          ...common,
          existingDecisions: [
            decision,
            { ...decision, sample: { ...decision.sample, policyVersion: 2 } },
          ],
        }),
    ).toThrow("mixed recorded policy versions");
    expect(
      () =>
        new GrpoTrajectoryTurnSelector({
          ...common,
          existingDecisions: [{ ...decision, trajectoryId: "other" }],
        }),
    ).toThrow("does not match trajectory-1");
  });
});
