import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import type { RunConfig } from "../config.js";
import type { RouterEvalCard } from "../evals.js";
import type { GrpoPolicyClient } from "../orchestration/policyClient.js";
import type { GrpoPolicyHealth } from "../orchestration/policyProtocol.js";
import { writeJson } from "../storage/json.js";
import {
  assertPolicyContinuity,
  groupRefs,
  readUpdates,
  taskGroups,
  updateDir,
  updateId,
  type RunOptions,
  type RunState,
} from "./runState.js";

const roots: string[] = [];

afterEach(async () => {
  await Promise.all(roots.splice(0).map(async (root) => await rm(root, { recursive: true, force: true })));
});

const evals: RouterEvalCard[] = [{
  id: "eval_swe",
  name: "SWE",
  description: "Resolved issues.",
  min_score: 0,
  max_score: 100,
  scores: [{ model_id: "openai/gpt-5", score: 50, thinking_level: null }],
}];

describe("task groups", () => {
  it("repeats tasks epoch-major with one seed per group", () => {
    const rows = [{ instance_id: "a" }, { instance_id: "b" }];

    const noiseless = { path: "evals.json", imputation: true, noise: 0 };
    expect(taskGroups(rows, evals, { epochs: 1, seed: 42, evals: noiseless }).map(({ taskKey, seed }) => [taskKey, seed]))
      .toEqual([["a", 42], ["b", 43]]);
    expect(taskGroups(rows, evals, { epochs: 2, seed: 7, evals: noiseless }).map(({ taskKey, seed }) => [taskKey, seed]))
      .toEqual([
        ["a--epoch-1", 7],
        ["b--epoch-1", 8],
        ["a--epoch-2", 9],
        ["b--epoch-2", 10],
      ]);
  });

  it("gives each group its own seeded eval noise", () => {
    const config = { epochs: 1, seed: 42, evals: { path: "evals.json", imputation: true, noise: 0.01 } };
    const [first, second] = taskGroups([{ instance_id: "a" }, { instance_id: "b" }], evals, config);
    const score = (group: typeof first) => group!.evals[0]!.scores[0]!.score;

    expect(score(first)).not.toBe(score(second));
    expect(Math.abs(score(first) - 50)).toBeLessThanOrEqual(2.5);
    expect(taskGroups([{ instance_id: "a" }], evals, config)[0]!.evals).toEqual(first!.evals);
  });
});

describe("group refs and update continuity", () => {
  const noiseless = { path: "evals.json", imputation: true, noise: 0 };
  const groups = taskGroups(
    ["a", "b", "c"].map((id) => ({ instance_id: id })),
    evals,
    { epochs: 1, seed: 1, evals: noiseless },
  );

  it("names each group and its directory", () => {
    expect(groupRefs(runOptions("/runs/r"), { groups })[2]).toMatchObject({
      index: 2,
      groupId: "r-task-003",
      outDir: "/runs/r/tasks/c/grpo",
    });
  });

  it("chains completed updates and tolerates the one in flight", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-run-state-"));
    roots.push(outDir);
    const options = runOptions(outDir);
    const state: RunState = { groups, policyAtLaunch: health(0) };
    const plan = (number: number, policyVersion: number) => ({
      schemaVersion: 1,
      kind: "grpo_update_plan",
      updateId: updateId(options.runId, number),
      groupIds: [`${options.runId}-task-00${number}`],
      policyVersion,
    });
    await writeJson(join(updateDir(outDir, 1), "plan.json"), plan(1, 0));
    await writeJson(join(updateDir(outDir, 1), "result.json"), { ...plan(1, 0), nextPolicyVersion: 1 });

    await expect(assertPolicyContinuity(options, state, client(1))).resolves.toBeUndefined();
    await expect(assertPolicyContinuity(options, state, client(2))).rejects.toThrow(
      "server is v2, but completed updates require v1",
    );
    await writeJson(join(updateDir(outDir, 2), "plan.json"), plan(2, 1));
    await expect(readUpdates(outDir, options.runId)).resolves.toMatchObject({
      completed: [{ updateId: updateId(options.runId, 1) }],
      inFlight: { updateId: updateId(options.runId, 2) },
    });
    await expect(assertPolicyContinuity(options, state, client(2))).resolves.toBeUndefined();

    await writeJson(join(updateDir(outDir, 2), "plan.json"), plan(2, 5));
    await writeJson(join(updateDir(outDir, 2), "result.json"), { ...plan(2, 5), nextPolicyVersion: 6 });
    await expect(assertPolicyContinuity(options, state, client(6))).rejects.toThrow(
      "chain is broken at",
    );
  });

  it("rejects update records that do not belong to their slot", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-run-state-"));
    roots.push(outDir);
    const runId = outDir.split("/").at(-1)!;
    const plan = {
      schemaVersion: 1,
      kind: "grpo_update_plan",
      updateId: updateId(runId, 1),
      groupIds: [`${runId}-task-001`],
      policyVersion: 0,
    };
    await writeJson(join(updateDir(outDir, 1), "plan.json"), { ...plan, updateId: "other-run-update-0001" });
    await expect(readUpdates(outDir, runId)).rejects.toThrow("is not");
    await writeJson(join(updateDir(outDir, 1), "plan.json"), plan);
    await writeJson(join(updateDir(outDir, 1), "result.json"), {
      ...plan,
      groupIds: [`${runId}-task-002`],
      nextPolicyVersion: 1,
    });
    await expect(readUpdates(outDir, runId)).rejects.toThrow("does not match its plan");
  });
});

function runOptions(outDir: string): RunOptions {
  return {
    config: {} as RunConfig,
    configDir: "/",
    frozenResolveSha256: null,
    outDir,
    runId: outDir.split("/").at(-1)!,
    mode: "train",
    continueCheckpoint: false,
  };
}

function health(policyVersion: number): GrpoPolicyHealth {
  return {
    schemaVersion: 1,
    kind: "grpo_policy_health",
    model: "test",
    initialization: "base_model",
    policyVersion,
    appliedUpdateCount: policyVersion,
    lastAppliedUpdate: null,
    healthy: true,
    error: null,
  };
}

function client(policyVersion: number): GrpoPolicyClient {
  return { health: async () => health(policyVersion) } as unknown as GrpoPolicyClient;
}
