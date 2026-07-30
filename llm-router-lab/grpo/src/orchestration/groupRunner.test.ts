import { mkdir, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import { writeJson } from "../storage/json.js";
import {
  combineTrajectoryContinuation,
  readReusableGrpoTrajectoryResult,
} from "./groupArtifacts.js";
import { recoverGrpoPolicyUpdate } from "./groupPolicyUpdate.js";
import { preferredActionShare, runGrpoTaskGroup } from "./groupRunner.js";
import type { GrpoGroupResult } from "./groupTypes.js";
import type { GrpoTurnDecision } from "./turnSelector.js";

const roots: string[] = [];

function publicEvalCatalogForCandidates(
  candidates: Array<{ model: string; reasoningEffort: string }>,
) {
  return Array.from({ length: 7 }, (_, index) => ({
    id: `eval-${index}`,
    name: `Eval ${index}`,
    description: `Description ${index}`,
    min_score: 0,
    max_score: 100,
    source_id: "test",
    source_name: "Test",
    source_url: "https://example.test",
    harness: "test",
    updated_at: "2026-07-20T00:00:00Z",
    scores: candidates.map((candidate) => ({
      model_id: candidate.model,
      thinking_level: candidate.reasoningEffort,
      score: 50,
      notes: null,
      source_row_name: null,
      source_date: null,
      last_synced_at: null,
      sample_count: null,
    })),
  }));
}

afterEach(async () => {
  await Promise.all(
    roots.splice(0).map(async (root) => await rm(root, { recursive: true, force: true })),
  );
});

describe("GRPO task groups", () => {
  it("recovers a committed policy update from health and persists its receipt", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-policy-update-"));
    roots.push(outDir);
    const result = {
      schemaVersion: 1 as const,
      kind: "grpo_policy_update" as const,
      previousPolicyVersion: 9,
      policyVersion: 10,
      decisionCount: 120,
      skippedDecisionCount: 0,
      loss: 0.1,
      clipFraction: 0.2,
      checkpointPath: "/checkpoints/run/checkpoint-0010",
    };
    const health = vi.fn(async () => ({
      policyVersion: 10,
      lastAppliedUpdate: { updateId: "group-10", result },
    }));
    const update = vi.fn();
    const args = {
      outDir,
      groupId: "group-10",
      policyVersion: 9,
      decisions: [{}] as never,
      policyClient: { health, update } as never,
    };

    await expect(recoverGrpoPolicyUpdate(args)).resolves.toEqual(result);
    expect(update).not.toHaveBeenCalled();
    expect(
      JSON.parse(
        await readFile(join(outDir, "policy-update-result.json"), "utf8"),
      ),
    ).toMatchObject({
      kind: "grpo_policy_update_receipt",
      updateId: "group-10",
      result,
    });

    health.mockRejectedValue(new Error("health should not be called after receipt"));
    await expect(recoverGrpoPolicyUpdate(args)).resolves.toEqual(result);
  });

  it("combines a resumed suffix with its prior paid trajectory", () => {
    const prior = {
      record: {
        trajectoryId: "rollout-001",
        startSnapshotId: "root",
        finalSnapshotId: "turn-39",
        turns: 39,
        modelCalls: 39,
        durationMs: 100,
        status: "turn_error",
      },
      preTurnSnapshots: [{ snapshotId: "root", depth: 0 }],
      steps: Array.from({ length: 39 }, () => ({})),
      turnCount: 39,
    } as never;
    const continuation = {
      record: {
        trajectoryId: "rollout-001",
        startSnapshotId: "turn-39",
        finalSnapshotId: "turn-40",
        turns: 1,
        modelCalls: 1,
        durationMs: 25,
        status: "max_turns",
        testsPassed: false,
      },
      preTurnSnapshots: [{ snapshotId: "turn-39", depth: 39 }],
      steps: [{}],
      turnCount: 1,
    } as never;

    expect(combineTrajectoryContinuation(prior, continuation)).toMatchObject({
      record: {
        startSnapshotId: "root",
        finalSnapshotId: "turn-40",
        turns: 40,
        modelCalls: 40,
        durationMs: 125,
        testsPassed: false,
      },
      turnCount: 40,
    });
  });

  it("reruns failed trajectories instead of treating them as completed", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-failed-trajectory-"));
    roots.push(outDir);
    await writeJson(join(outDir, "trajectory-results", "rollout-001.json"), {
      record: {
        trajectoryId: "rollout-001",
        status: "model_error",
      },
      steps: [],
    });

    await expect(readReusableGrpoTrajectoryResult(outDir, "rollout-001")).resolves.toBeUndefined();
  });

  it("returns a durable completed result without touching paid dependencies", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-completed-group-"));
    roots.push(outDir);
    const stored = {
      schemaVersion: 1,
      kind: "grpo_group_result",
      groupId: "group-1",
      taskId: "task-1",
      groupSeed: 42,
      trajectoryCount: 2,
      policyVersion: 0,
      nextPolicyVersion: 1,
      totalCostUsd: 1.25,
      rewardGroup: {
        schemaVersion: 1,
        kind: "grpo_reward_group",
        costPenaltyWeight: 0.05,
        agentStepPenaltyWeight: 0,
        agentStepPenaltyBasis: "extra_model_calls",
        thinkingTokenPenaltyWeight: 0,
        preferenceBonusWeight: 0,
        meanReward: 0.5,
        rewardStandardDeviation: 0.5,
        hasLearningSignal: true,
        trajectories: [],
      },
      policyUpdate: {
        schemaVersion: 1,
        kind: "grpo_policy_update",
        previousPolicyVersion: 0,
        policyVersion: 1,
        decisionCount: 2,
        loss: 0.1,
        clipFraction: 0,
        checkpointPath: "/tmp/checkpoint-0001",
      },
      createdAt: "2026-07-14T00:00:00.000Z",
    } satisfies GrpoGroupResult;
    await writeJson(join(outDir, "group-result.json"), stored);
    const manager = {
      snapshotExists: vi.fn(),
      createBaseSnapshot: vi.fn(),
      close: vi.fn(),
    };
    const experiment = { publicEvalCatalog: [], buildRoutingState: vi.fn() };
    const policyClient = { sample: vi.fn(), update: vi.fn(), health: vi.fn() };

    const result = await runGrpoTaskGroup({
      groupId: "group-1",
      outDir,
      run: {} as never,
      manager: manager as never,
      experiment: experiment as never,
      evalPermutation: {} as never,
      policyClient: policyClient as never,
      trajectoryCount: 2,
      trajectoryConcurrency: 2,
    });

    expect(result).toEqual(stored);
    expect(manager.snapshotExists).not.toHaveBeenCalled();
    expect(experiment.buildRoutingState).not.toHaveBeenCalled();
    expect(policyClient.update).not.toHaveBeenCalled();
  });

  it("accepts a single-trajectory completed evaluation without a policy update", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-completed-evaluation-"));
    roots.push(outDir);
    const stored = {
      schemaVersion: 1,
      kind: "grpo_group_result",
      groupId: "evaluation-1",
      taskId: "task-1",
      groupSeed: 42,
      trajectoryCount: 1,
      policyVersion: 3,
      nextPolicyVersion: 3,
      totalCostUsd: 0.25,
      rewardGroup: null,
      policyUpdate: null,
      createdAt: "2026-07-14T00:00:00.000Z",
    } satisfies GrpoGroupResult;
    await writeJson(join(outDir, "group-result.json"), stored);
    const policyClient = { sample: vi.fn(), update: vi.fn(), health: vi.fn() };

    const result = await runGrpoTaskGroup({
      groupId: "evaluation-1",
      outDir,
      run: {} as never,
      manager: {} as never,
      experiment: {} as never,
      evalPermutation: {} as never,
      policyClient: policyClient as never,
      trajectoryCount: 1,
      trajectoryConcurrency: 1,
      updatePolicy: false,
    });

    expect(result).toEqual(stored);
    expect(policyClient.update).not.toHaveBeenCalled();
  });

  it("recovers an existing setup directory that has no group manifest yet", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-incomplete-manifest-"));
    roots.push(outDir);
    await mkdir(join(outDir, "debug", "paths", "rollout-001", "turn-001"), { recursive: true });
    await writeJson(join(outDir, "debug", "paths", "rollout-001", "turn-001", "routing-decision.json"), {
      schemaVersion: 1,
      kind: "grpo_turn_decision",
      trajectoryId: "rollout-001",
      turnIndex: 0,
      sample: { policyVersion: 0 },
    });
    await writeJson(join(outDir, "trajectory-results", "rollout-001.json"), {
      record: {
        schemaVersion: 1,
        kind: "sandbox_trajectory",
        runId: "group-1",
        task: { environment: "test", taskId: "task-1" },
        trajectoryId: "rollout-001",
        policy: "grpo",
        status: "completed",
        startSnapshotId: "root",
        finalSnapshotId: "final",
        turns: 1,
        modelCalls: 1,
        testsPassed: true,
        durationMs: 1,
      },
      preTurnSnapshots: [{ snapshotId: "root", depth: 0 }],
      steps: [],
      turnCount: 1,
    });
    const createBaseSnapshot = vi.fn(async () => "root-snapshot");

    const result = await runGrpoTaskGroup({
      groupId: "group-1",
      outDir,
      run: {
        task: { environment: "test", taskId: "task-1" },
        message: "fix task",
        workingDir: "/workspace",
        outDir,
        sandbox: { workdir: "/workspace" },
        testCommand: "true",
        maxTurns: 1,
      },
      manager: {
        createBaseSnapshot,
        snapshotExists: vi.fn(async () => true),
        createSandboxFromSnapshot: vi.fn(),
        snapshot: vi.fn(),
        close: vi.fn(),
      } as never,
      experiment: {
        publicEvalCatalog: publicEvalCatalogForCandidates([
          { model: "openai/gpt-5-mini", reasoningEffort: "low" },
          { model: "openai/gpt-5", reasoningEffort: "high" },
        ]),
        buildRoutingState: vi.fn(async () => ({
          routing: {
            candidates: [
              { model: "openai/gpt-5-mini", reasoningEffort: "low" },
              { model: "openai/gpt-5", reasoningEffort: "high" },
            ],
          },
          selectorInput: {},
        })),
      } as never,
      evalPermutation: {
        schemaVersion: 1,
        kind: "grpo_eval_permutation",
        seed: 42,
        seeds: { count: 1, sample: 2, order: 3, jitter: 4 },
        minCardCount: 0,
        maxCardCount: 0,
        evals: [],
      },
      policyClient: { sample: vi.fn(), update: vi.fn(), health: vi.fn() } as never,
      trajectoryCount: 1,
      trajectoryConcurrency: 1,
      updatePolicy: false,
    });

    expect(result).toMatchObject({
      groupId: "group-1",
      policyVersion: 0,
      nextPolicyVersion: 0,
      rewardGroup: null,
      policyUpdate: null,
    });
    expect(createBaseSnapshot).toHaveBeenCalledOnce();
    await expect(readFile(join(outDir, "manifest.json"), "utf8")).resolves.toContain(
      '"rootSnapshotId": "root-snapshot"',
    );
  });

  it("requires grouped trajectories when policy updates are enabled", async () => {
    await expect(
      runGrpoTaskGroup({
        groupId: "training-1",
        outDir: "/unused",
        run: {} as never,
        manager: {} as never,
        experiment: {} as never,
        evalPermutation: {} as never,
        policyClient: {} as never,
        trajectoryCount: 1,
        trajectoryConcurrency: 1,
      }),
    ).rejects.toThrow("at least 2");
  });

  it("validates the agent-step penalty before touching paid dependencies", async () => {
    await expect(
      runGrpoTaskGroup({
        groupId: "training-1",
        outDir: "/unused",
        run: {} as never,
        manager: {} as never,
        experiment: {} as never,
        evalPermutation: {} as never,
        policyClient: {} as never,
        trajectoryCount: 2,
        trajectoryConcurrency: 2,
        agentStepPenaltyWeight: 0.95,
      }),
    ).rejects.toThrow("agent step penalty weight");
  });

  it("treats missing routing decisions as zero preferred-action share", () => {
    const preferredModels = new Set(["fireworks/deepseek-v4-pro"]);

    expect(preferredActionShare([], preferredModels)).toBe(0);
    expect(preferredActionShare([
      { candidate: { model: "fireworks/deepseek-v4-pro", reasoningEffort: "high" } },
      { candidate: { model: "fireworks/deepseek-v4-flash", reasoningEffort: "high" } },
    ] as GrpoTurnDecision[], preferredModels)).toBe(0.5);
    expect(preferredActionShare([
      {
        candidate: { model: "fireworks/deepseek-v4-flash", reasoningEffort: "high" },
        servedCandidate: { model: "fireworks/deepseek-v4-pro", reasoningEffort: "high" },
      },
    ] as GrpoTurnDecision[], preferredModels)).toBe(1);
  });

  it("refuses to reuse a completed result for a different group id", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-completed-group-"));
    roots.push(outDir);
    await writeJson(join(outDir, "group-result.json"), {
      schemaVersion: 1,
      kind: "grpo_group_result",
      groupId: "other-group",
    });

    await expect(
      runGrpoTaskGroup({
        groupId: "group-1",
        outDir,
        run: {} as never,
        manager: {} as never,
        experiment: {} as never,
        evalPermutation: {} as never,
        policyClient: {} as never,
        trajectoryCount: 2,
        trajectoryConcurrency: 2,
      }),
    ).rejects.toThrow("belongs to other-group");
  });
});
