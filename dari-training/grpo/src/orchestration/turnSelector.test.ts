import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { createRootNodeState } from "../agent/nodeState.js";
import type { ProductionRoutingExperiment } from "../routing/productionRouting.js";
import type { GrpoPolicyClient } from "./policyClient.js";
import {
  GrpoTrajectoryTurnSelector,
  grpoTrajectoryPromptCacheKey,
  type GrpoTurnDecision,
} from "./turnSelector.js";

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
        fixed_turn_cost_estimate: {
          output_tokens_per_turn: 400,
          assumed_reasoning_effort: candidate.reasoningEffort,
          projections: [
            { projected_turns: 1, total_cost_usd: index + 1 },
            { projected_turns: 10, total_cost_usd: (index + 1) * 8 },
            { projected_turns: 100, total_cost_usd: (index + 1) * 60 },
          ],
        },
      })),
      messages: [],
    },
  };
}

function productionExperiment(
  overrides: Partial<ProductionRoutingExperiment> = {},
): ProductionRoutingExperiment {
  return {
    publicEvalCatalog: [],
    sourceRoutingStrategy: "dari",
    speculativeRouting: false,
    buildRoutingState: async () => productionState(),
    runRoutedInteraction: async (args) => {
      const state = productionState();
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates: state.routing.candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: state.selectorInput,
        selectorRequest: {
          model: "production-selector",
          messages: [{ role: "system", content: "production selector" }],
        },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      return productionRuntimeResult(
        selectorRun.decision.selectedModel,
        selectorRun.decision.reasoningEffort,
      );
    },
    ...overrides,
  };
}

describe("GRPO trajectory turn selector", () => {
  it("derives stable cache keys scoped to the group and trajectory", () => {
    const first = grpoTrajectoryPromptCacheKey("group-1", "trajectory-1");

    expect(first).toBe(grpoTrajectoryPromptCacheKey("group-1", "trajectory-1"));
    expect(first).not.toBe(grpoTrajectoryPromptCacheKey("group-1", "trajectory-2"));
    expect(first).not.toBe(grpoTrajectoryPromptCacheKey("group-2", "trajectory-1"));
    expect(first).toHaveLength(64);
  });

  it("shares action permutations but uses distinct trajectory sampling seeds", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const experiment = productionExperiment({
      buildRoutingState: vi.fn(async () => productionState()),
    });
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1, 2, 3],
      tokenLogprobs: [-0.1, -0.2, -0.3],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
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
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const second = new GrpoTrajectoryTurnSelector({
      experiment,
      evals: [],
      policyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-2",
      artifactsRoot: root,
    });

    const firstModel = await routedModelForTurn(first, 0, state);
    const secondModel = await routedModelForTurn(second, 0, state);

    expect(firstModel).toBeDefined();
    expect(secondModel).toBeDefined();
    expect(first.decisions[0]?.actionSeed).not.toBe(second.decisions[0]?.actionSeed);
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

  it("holds a leased candidate without consulting the policy until expiry", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const sample = vi.fn(async (_request: { leaseTurns?: number[] }) => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A","turns":5}',
      completionTokenIds: [1, 2, 3],
      tokenLogprobs: [-0.1, -0.2, -0.3],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 0,
    }));
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment(),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      leaseTurns: [5, 10, 30],
      decisionTurnLag: 2,
    });

    // Turn 0 samples once and commits to a five-turn lease.
    await routedModelForTurn(selector, 0, state);
    expect(sample).toHaveBeenCalledTimes(1);
    expect(selector.decisions).toHaveLength(1);
    expect(selector.decisions[0]).toMatchObject({ action: "A", leaseTurns: 5 });
    expect(sample.mock.calls[0]?.[0]).toMatchObject({ leaseTurns: [5, 10, 30] });

    // Turns 1-4 are covered by the lease: no sampling, no new decisions.
    for (let turn = 1; turn < 5; turn += 1) {
      await routedModelForTurn(selector, turn, state);
    }
    expect(sample).toHaveBeenCalledTimes(1);
    expect(selector.decisions).toHaveLength(1);
    const stashed = JSON.parse(
      await readFile(
        join(root, "trajectory-1", "turn-004", "lease-observation.json"),
        "utf8",
      ),
    );
    expect(stashed.state.selectorInput.lease_history).toEqual([
      expect.objectContaining({ requested_turns: 5, completed_turns: 3 }),
    ]);

    // Turn 5 is past the lease: the policy is consulted again.
    await routedModelForTurn(selector, 5, state);
    expect(sample).toHaveBeenCalledTimes(2);
    expect(selector.decisions).toHaveLength(2);
    expect(selector.decisions[1]).toMatchObject({ turnIndex: 5, leaseTurns: 5 });
  });

  it("rejects a policy update in the middle of a trajectory", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    let policyVersion = 0;
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment(),
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          policyVersion: policyVersion++,
        }),
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await routedModelForTurn(selector, 0, state);
    await expect(routedModelForTurn(selector, 1, state)).rejects.toThrow("policy changed within trajectory");
  });

  it("does not lock a policy version until a decision is recorded", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment(),
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"Z"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          policyVersion: 4,
        }),
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await expect(routedModelForTurn(selector, 0, state)).rejects.toThrow("unavailable action Z");
    expect(selector.decisions).toHaveLength(0);
    expect(() => selector.expectedPolicyVersion()).toThrow("has no policy decisions");
  });

  it("passes the prior routed candidate into production state on later turns", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const buildRoutingState = vi.fn(async () => productionState());
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ buildRoutingState }),
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          policyVersion: 0,
        }),
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await routedModelForTurn(selector, 0, state);
    await routedModelForTurn(selector, 1, state);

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

  it("feeds a completed prefix hit into the next routing state and provider call", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const prefixHit = { hash: "a".repeat(64), conversation_id: "conversation-1" };
    const buildRoutingState = vi.fn(async () => productionState());
    let callCount = 0;
    const runRoutedInteraction = vi.fn(async (args) => {
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates: productionState().routing.candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: productionState().selectorInput,
        selectorRequest: { model: "production-selector", messages: [] },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      const result = productionRuntimeResult(
        selectorRun.decision.selectedModel,
        selectorRun.decision.reasoningEffort,
      );
      callCount += 1;
      return callCount === 1 ? { ...result, prefixHit } : result;
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ buildRoutingState, runRoutedInteraction }),
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          policyVersion: 0,
        }),
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    await routedModelForTurn(selector, 0, state);
    await routedModelForTurn(selector, 1, state);

    expect(buildRoutingState).toHaveBeenNthCalledWith(
      1,
      expect.not.objectContaining({ prefixHits: expect.anything() }),
    );
    expect(buildRoutingState).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ prefixHits: [prefixHit] }),
    );
    expect(runRoutedInteraction).toHaveBeenNthCalledWith(
      2,
      expect.objectContaining({ prefixHits: [prefixHit] }),
    );
    const promptCacheKeys = runRoutedInteraction.mock.calls.map(
      ([args]) => args.interaction.promptCacheKey,
    );
    expect(promptCacheKeys).toEqual([
      grpoTrajectoryPromptCacheKey("group-1", "trajectory-1"),
      grpoTrajectoryPromptCacheKey("group-1", "trajectory-1"),
    ]);
  });

  it("uses the first current candidate as placeholder when speculation drops the prior candidate", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const previous = { model: "fireworks/dropped", reasoningEffort: "high" };
    const current = { model: "openai/gpt-5.5", reasoningEffort: "off" };
    let runtimePreviousDecision: unknown;
    const buildRoutingState = vi.fn(async () => ({
      ...productionState(),
      routing: { candidates: [current] },
    }));
    const runRoutedInteraction = vi.fn(async (args) => {
      runtimePreviousDecision = args.previousDecision;
      return productionRuntimeResult(current.model, current.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({
        speculativeRouting: true,
        buildRoutingState,
        runRoutedInteraction,
      }),
      evals: [],
      policyClient: {} as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      existingDecisions: [{
        schemaVersion: 1,
        kind: "grpo_turn_decision",
        trajectoryId: "trajectory-1",
        turnIndex: 0,
        actionSeed: 1,
        sampleSeed: 2,
        action: "A",
        candidate: previous,
        anonymousState: {},
        sample: { policyVersion: 0 },
        artifactPath: join(root, "decision.json"),
      } as unknown as GrpoTurnDecision],
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });

    const selection = await selector.runtimeSelectionForTurn(1, state);
    expect(selection.modelRef).toEqual({
      provider: "openai",
      model: "gpt-5.5",
      thinkingLevel: "off",
    });

    const stream = await selection.streamFn!(
      {} as never,
      { systemPrompt: state.instructions, messages: [], tools: [] },
      {},
    );
    await stream.result();

    expect(buildRoutingState).toHaveBeenCalledWith(
      expect.objectContaining({ previousDecision: expect.objectContaining(previous) }),
    );
    expect(runtimePreviousDecision).toMatchObject(previous);
  });

  it("records the served speculative candidate separately from the sampled policy action", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const candidates = productionState().routing.candidates;
    const served = candidates[0]!;
    const sampled = candidates[1]!;
    const buildRoutingState = vi.fn(async () => productionState());
    const runtimePreviousDecisions: unknown[] = [];
    const runRoutedInteraction = vi.fn(async (args) => {
      runtimePreviousDecisions.push(args.previousDecision);
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: productionState().selectorInput,
        selectorRequest: { model: "production-selector", messages: [] },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      expect(selectorRun.decision).toMatchObject({
        selectedModel: sampled.model,
        reasoningEffort: sampled.reasoningEffort,
      });
      return productionRuntimeResult(served.model, served.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({
        speculativeRouting: true,
        buildRoutingState,
        runRoutedInteraction,
      }),
      evals: [],
      policyClient: {
        sample: async () => ({
          schemaVersion: 1,
          kind: "grpo_policy_sample",
          completion: '{"action":"A"}',
          completionTokenIds: [1],
          tokenLogprobs: [-0.1],
          thinkingTokenCount: 0,
          forcedThinkingSuffixTokenCount: 0,
          policyVersion: 0,
        }),
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      existingDecisions: [{
        schemaVersion: 1,
        kind: "grpo_turn_decision",
        trajectoryId: "trajectory-1",
        turnIndex: 0,
        actionSeed: 1,
        sampleSeed: 2,
        action: "B",
        candidate: served,
        servedCandidate: served,
        anonymousState: {},
        sample: { policyVersion: 0 },
        artifactPath: join(root, "decision.json"),
      } as unknown as GrpoTurnDecision],
    });

    const selection = await selector.runtimeSelectionForTurn(1, state);
    const stream = await selection.streamFn!(
      {} as never,
      { systemPrompt: state.instructions, messages: [], tools: [] },
      {},
    );
    await stream.result();

    expect(selection.resolvedModelRef?.()).toEqual({
      provider: "fireworks",
      model: "deepseek-v4-flash",
      thinkingLevel: "high",
    });
    expect(selector.decisions.at(-1)).toMatchObject({
      candidate: sampled,
      servedCandidate: served,
    });
    await selector.runtimeSelectionForTurn(2, state);
    expect(buildRoutingState).toHaveBeenLastCalledWith(
      expect.objectContaining({ previousDecision: expect.objectContaining(served) }),
    );
    expect(buildRoutingState).not.toHaveBeenLastCalledWith(
      expect.objectContaining({ previousDecision: expect.objectContaining(sampled) }),
    );
    expect(runtimePreviousDecisions[0]).toMatchObject(served);
  });

  it("retries decision recording after a failed artifact write", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const blocker = join(root, "trajectory-1");
    await writeFile(blocker, "not a directory", "utf8");
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1],
      tokenLogprobs: [-0.1],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 0,
    }));
    const runRoutedInteraction = vi.fn(async (args) => {
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates: productionState().routing.candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: productionState().selectorInput,
        selectorRequest: { model: "production-selector", messages: [] },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      return productionRuntimeResult(selectorRun.decision.selectedModel, selectorRun.decision.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ runRoutedInteraction }),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const selection = await selector.runtimeSelectionForTurn(0, state);

    const firstStream = await selection.streamFn!(
      {} as never,
      { systemPrompt: state.instructions, messages: [], tools: [] },
      {},
    );
    const first = await firstStream.result();
    expect(first.stopReason).toBe("error");
    expect(selector.decisions).toHaveLength(0);

    await rm(blocker, { force: true });
    const secondStream = await selection.streamFn!(
      {} as never,
      { systemPrompt: state.instructions, messages: [], tools: [] },
      {},
    );
    const second = await secondStream.result();

    expect(second.stopReason).toBe("stop");
    expect(selector.decisions).toHaveLength(1);
    expect(sample).toHaveBeenCalledTimes(1);
    expect(runRoutedInteraction).toHaveBeenCalledTimes(2);
  });

  it("samples through a production runtime selector adapter", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1],
      tokenLogprobs: [-0.1],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 7,
    }));
    const runRoutedInteraction = vi.fn(async (args) => {
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates: productionState().routing.candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: productionState().selectorInput,
        selectorRequest: {
          model: "production-selector",
          messages: [{ role: "system", content: "production selector" }],
        },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      return productionRuntimeResult(selectorRun.decision.selectedModel, selectorRun.decision.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ runRoutedInteraction }),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });

    const selection = await selector.runtimeSelectionForTurn(0, state);
    expect(selector.decisions).toHaveLength(0);
    const stream = await selection.streamFn!(
      {} as never,
      { systemPrompt: state.instructions, messages: [], tools: [] },
      {},
    );
    const message = await stream.result();

    expect(message.role).toBe("assistant");
    expect(selector.decisions).toHaveLength(1);
    expect(selector.decisions[0]?.sample.policyVersion).toBe(7);
    expect(runRoutedInteraction).toHaveBeenCalledWith(
      expect.objectContaining({
        selectorBackend: expect.objectContaining({ select: expect.any(Function) }),
      }),
    );
    expect(selection.resolvedModelRef?.()).toMatchObject({
      provider: selector.decisions[0]?.candidate.model.split("/", 1)[0],
      thinkingLevel: selector.decisions[0]?.candidate.reasoningEffort,
    });
  });

  it("keeps the provider interaction full while compacting only the policy selector view", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const fullSelectorMessages = [
      {
        role: "user",
        content: [
          { type: "text", text: "original task" },
          { type: "image_url", image_url: { url: "data:image/png;base64,visible-image" } },
        ],
      },
      { role: "assistant", content: `old-${"a".repeat(900)}` },
      {
        role: "tool",
        tool_call_id: "call-new",
        content: [{ type: "text", text: "latest result" }],
      },
    ];
    const builtInteractions: unknown[] = [];
    const runInteractions: unknown[] = [];
    const sampledPrompts: unknown[] = [];
    const buildRoutingState = vi.fn(async (args) => {
      builtInteractions.push(args.interaction);
      return productionState();
    });
    const runRoutedInteraction = vi.fn(async (args) => {
      runInteractions.push(args.interaction);
      const selectorRun = await args.selectorBackend.select({
        messages: fullSelectorMessages,
        candidates: productionState().routing.candidates,
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: {
          ...productionState().selectorInput,
          messages: fullSelectorMessages,
        },
        selectorRequest: { model: "production-selector", messages: [] },
        startedAt: Date.now(),
        modelFallbackEnabled: false,
      });
      return productionRuntimeResult(selectorRun.decision.selectedModel, selectorRun.decision.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ buildRoutingState, runRoutedInteraction }),
      evals: [],
      policyClient: {
        sample: async (args: unknown) => {
          sampledPrompts.push(args);
          return {
            schemaVersion: 1,
            kind: "grpo_policy_sample",
            completion: '{"action":"A"}',
            completionTokenIds: [1],
            tokenLogprobs: [-0.1],
            thinkingTokenCount: 0,
            forcedThinkingSuffixTokenCount: 0,
            policyVersion: 0,
          };
        },
      } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      routerHistoryCharBudget: 700,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    state.messages = [
      {
        role: "user",
        content: [
          { type: "text", text: "original task" },
          { type: "image", mimeType: "image/png", data: "visible-image" },
        ],
        timestamp: 1,
      },
      {
        role: "assistant",
        content: [{ type: "text", text: `old-${"a".repeat(900)}` }],
        timestamp: 2,
      },
      {
        role: "toolResult",
        toolCallId: "call-new",
        toolName: "read",
        content: [{ type: "text", text: "latest result" }],
        isError: false,
        timestamp: 3,
      },
    ] as typeof state.messages;

    const selection = await selector.runtimeSelectionForTurn(0, state);
    const stream = await selection.streamFn!(
      {} as never,
      { systemPrompt: "full context", messages: [], tools: [] },
      { sessionId: "placeholder-cache-key" },
    );
    await stream.result();

    expect(runInteractions[0]).toEqual(builtInteractions[0]);
    expect((runInteractions[0] as Record<string, unknown>)["promptCacheKey"]).toBe(
      grpoTrajectoryPromptCacheKey("group-1", "trajectory-1"),
    );
    const serializedInteraction = JSON.stringify(runInteractions[0]);
    expect(serializedInteraction).not.toContain("Router-only compaction");
    expect(serializedInteraction).not.toContain("[router history truncated]");
    expect(serializedInteraction).toContain(`old-${"a".repeat(900)}`);
    expect(serializedInteraction).toContain("data:image/png;base64,visible-image");
    expect(serializedInteraction).toContain("latest result");
    expect(serializedInteraction).not.toContain("placeholder-cache-key");

    const serializedPolicyPrompt = JSON.stringify(sampledPrompts[0]);
    expect(serializedPolicyPrompt).toContain("Router-only compaction");
    expect(serializedPolicyPrompt).toContain("latest result");
    expect(serializedPolicyPrompt).not.toContain(`old-${"a".repeat(900)}`);
  });

  it("returns only the trained primary action and leaves fallback ownership to production", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const sample = vi.fn(async () => ({
      schemaVersion: 1 as const,
      kind: "grpo_policy_sample" as const,
      completion: '{"action":"A"}',
      completionTokenIds: [1],
      tokenLogprobs: [-0.1],
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 0,
    }));
    const runRoutedInteraction = vi.fn(async (args) => {
      const selectorRun = await args.selectorBackend.select({
        messages: [],
        candidates: [
          { model: "openai/primary", reasoningEffort: "off" },
          { model: "anthropic/fallback", reasoningEffort: "off" },
        ],
        evals: args.evals,
        selectorModel: "production-selector",
        selectorInput: {
          candidate_pairs: [
            { model: "openai/primary", thinking_level: "off" },
            { model: "anthropic/fallback", thinking_level: "off" },
          ],
          imported_evals: [],
          previous_decision: null,
          cost_estimates: [],
          messages: [],
        },
        selectorRequest: { model: "production-selector", messages: [] },
        startedAt: Date.now(),
        modelFallbackEnabled: true,
        fallbackRequiresDifferentProvider: true,
      });
      expect(selectorRun.fallbackDecision).toBeUndefined();
      return productionRuntimeResult("fireworks/deepseek-v4-flash", "high");
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ runRoutedInteraction }),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });

    await expect(routedModelForTurn(selector, 0, createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    }))).resolves.toBeDefined();
    expect(selector.decisions).toHaveLength(1);
  });

  it("resamples after a rejected selector promise instead of caching the rejection", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const sample = vi.fn()
      .mockRejectedValueOnce(new Error("policy unavailable"))
      .mockResolvedValueOnce({
        schemaVersion: 1 as const,
        kind: "grpo_policy_sample" as const,
        completion: '{"action":"A"}',
        completionTokenIds: [1],
        tokenLogprobs: [-0.1],
        thinkingTokenCount: 0,
        forcedThinkingSuffixTokenCount: 0,
        policyVersion: 0,
      });
    const selectorArgs = {
      messages: [],
      candidates: productionState().routing.candidates,
      evals: [],
      selectorModel: "production-selector",
      selectorInput: productionState().selectorInput,
      selectorRequest: { model: "production-selector", messages: [] },
      startedAt: Date.now(),
      modelFallbackEnabled: false,
    };
    const runRoutedInteraction = vi.fn(async (args) => {
      await expect(args.selectorBackend.select(selectorArgs)).rejects.toThrow("policy unavailable");
      const selectorRun = await args.selectorBackend.select(selectorArgs);
      return productionRuntimeResult(selectorRun.decision.selectedModel, selectorRun.decision.reasoningEffort);
    });
    const selector = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment({ runRoutedInteraction }),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });

    await expect(routedModelForTurn(selector, 0, createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    }))).resolves.toBeDefined();
    expect(sample).toHaveBeenCalledTimes(2);
    expect(selector.decisions).toHaveLength(1);
  });

  it("rejects invalid production placeholder candidates", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-turn-selector-"));
    roots.push(root);
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    const cases: Array<[ReturnType<typeof productionState>, string]> = [
      [
        invalidProductionState([]),
        "requires at least one production candidate",
      ],
      [
        invalidProductionState([null]),
        "first production candidate is invalid",
      ],
      [
        invalidProductionState([{ model: "fireworks/model" }]),
        "first production candidate identity is invalid",
      ],
    ];

    for (const [routingState, message] of cases) {
      const selector = new GrpoTrajectoryTurnSelector({
        experiment: productionExperiment({
          buildRoutingState: async () => routingState,
        }),
        evals: [],
        policyClient: {} as GrpoPolicyClient,
        groupId: "group-1",
        groupSeed: 42,
        trajectoryId: `trajectory-${message.replaceAll(" ", "-")}`,
        artifactsRoot: root,
      });

      await expect(selector.runtimeSelectionForTurn(0, state)).rejects.toThrow(message);
    }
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
      thinkingTokenCount: 0,
      forcedThinkingSuffixTokenCount: 0,
      policyVersion: 3,
    }));
    const original = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment(),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
    });
    const state = createRootNodeState({
      task: { environment: "swebench_verified", taskId: "task-1" },
      message: "Fix the test.",
      instructions: "You are a coding agent.",
    });
    await routedModelForTurn(original, 0, state);

    const resumed = new GrpoTrajectoryTurnSelector({
      experiment: productionExperiment(),
      evals: [],
      policyClient: { sample } as unknown as GrpoPolicyClient,
      groupId: "group-1",
      groupSeed: 42,
      trajectoryId: "trajectory-1",
      artifactsRoot: root,
      existingDecisions: original.decisions,
    });

    expect(resumed.expectedPolicyVersion()).toBe(3);
    await expect(routedModelForTurn(resumed, 1, state)).resolves.toBeDefined();
    expect(resumed.decisions).toHaveLength(2);
    expect(resumed.decisions[1]?.actionSeed).toBe(resumed.decisions[0]?.actionSeed);
  });

  it("rejects corrupt resume decisions and missing policy history", () => {
    const common = {
      experiment: productionExperiment(),
      evals: [],
      policyClient: {} as GrpoPolicyClient,
      groupId: "group-1",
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

async function routedModelForTurn(
  selector: GrpoTrajectoryTurnSelector,
  turnIndex: number,
  state: ReturnType<typeof createRootNodeState>,
) {
  const selection = await selector.runtimeSelectionForTurn(turnIndex, state);
  const stream = await selection.streamFn!(
    {} as never,
    { systemPrompt: state.instructions, messages: [], tools: [] },
    {},
  );
  const message = await stream.result();
  if (message.stopReason === "error") {
    throw new Error(message.errorMessage ?? "routed runtime failed");
  }
  return selection.resolvedModelRef?.() ?? selection.modelRef;
}

function productionRuntimeResult(model: string, reasoningEffort: string) {
  const provider = model.split("/", 1)[0] ?? "unknown";
  const nativeModel = model.split("/").slice(1).join("/") || model;
  return {
    routing: {
      selectedModel: model,
      reasoningEffort,
      reason: "test runtime result",
    },
    output: {
      responseId: "resp_test",
      createdAtMs: 1_700_000_000_000,
      source: { provider, api: "openai-completions", model: nativeModel },
      items: [
        {
          type: "message",
          role: "assistant",
          content: [{ type: "text", text: "hello" }],
          contentShape: "parts",
        },
      ],
      usage: {
        input: 1,
        output: 1,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: 2,
        cost: { input: 0.001, output: 0.002, cacheRead: 0, cacheWrite: 0, total: 0.003 },
      },
      stopReason: "stop",
    },
  };
}

function invalidProductionState(candidates: unknown[]): ReturnType<typeof productionState> {
  return {
    ...productionState(),
    routing: { candidates },
  } as unknown as ReturnType<typeof productionState>;
}
