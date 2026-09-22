import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import type { GrpoPolicyHealth } from "../../orchestration/policyProtocol.js";
import type { ProductionRoutingExperiment } from "../../routing/productionRouting.js";
import type { JsonObject } from "../../types.js";
import { parseCli } from "../args.js";
import { resolveOptions, type RunGrpoOptions } from "./run-options.js";
import { expandRowsAcrossCandidateSets, loadOrCreateRunState, rowTaskKey } from "./run-state.js";

const roots: string[] = [];

const policyAtLaunch: GrpoPolicyHealth = {
  schemaVersion: 1,
  kind: "grpo_policy_health",
  model: "test-policy",
  initialization: "base_model",
  policyVersion: 0,
  appliedUpdateCount: 0,
  lastAppliedUpdate: null,
  healthy: true,
  error: null,
};

afterEach(async () => {
  await Promise.all(
    roots.splice(0).map(async (root) => await rm(root, { recursive: true, force: true })),
  );
});

function catalogCard(index: number): JsonObject {
  return {
    id: `eval-${index}`,
    name: `Benchmark ${index}`,
    description: `Benchmark ${index} description`,
    min_score: 0,
    max_score: 100,
    source_id: "test-source",
    source_name: "Test Source",
    source_url: `https://example.test/evals/${index}`,
    harness: "test-harness",
    updated_at: "2026-07-20T00:00:00Z",
    scores: [
      {
        model_id: "provider/model",
        score: 50,
        notes: null,
        thinking_level: null,
        source_row_name: null,
        source_date: null,
        last_synced_at: null,
        sample_count: null,
      },
    ],
  };
}

describe("SWE-bench GRPO run state", () => {
  it("freezes exact group-plan rows, seeds, and content hash", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-group-plan-state-"));
    roots.push(root);
    const outDir = join(root, "run");
    const setA = join(root, "setA.json");
    const setB = join(root, "setB.json");
    const evalCatalog = join(root, "eval-catalog.json");
    const groupPlan = join(root, "groups.json");
    await writeFile(setA, "{}\n", "utf8");
    await writeFile(setB, "{}\n", "utf8");
    await writeFile(
      evalCatalog,
      `${JSON.stringify(Array.from({ length: 12 }, (_, index) => catalogCard(index)))}\n`,
      "utf8",
    );
    const rows = Array.from({ length: 8 }, (_, index) => ({
      instance_id: `task-${index + 1}`,
      _candidate_set: index % 2 === 0 ? "setA" : "setB",
    }));
    await writeFile(
      groupPlan,
      `${JSON.stringify({
        schemaVersion: 1,
        kind: "grpo_group_plan",
        groups: rows.map((row, index) => ({ seed: 200 + index, row })),
      }, null, 2)}\n`,
      "utf8",
    );
    const flags = parseCli([
      "run-swebench-grpo",
      "--policy-endpoint",
      "https://policy.example.test",
      "--group-plan",
      groupPlan,
      "--candidate-sets",
      `${setA},${setB}`,
      "--eval-catalog",
      evalCatalog,
      "--out-dir",
      outDir,
    ]).flags;
    const options = resolveOptions(flags);
    const experiment: ProductionRoutingExperiment = {
      publicEvalCatalog: Array.from({ length: 12 }, (_, index) => catalogCard(index)),
      sourceRoutingStrategy: "dari",
      speculativeRouting: false,
      buildRoutingState: async () => {
        throw new Error("not used by run-state creation");
      },
      runRoutedInteraction: async () => {
        throw new Error("not used by run-state creation");
      },
    };

    const state = await loadOrCreateRunState(
      options,
      flags,
      experiment,
      { health: vi.fn(async () => policyAtLaunch) } as never,
    );

    expect(state.rows).toEqual(rows);
    expect(state.evalPermutations.map((permutation) => permutation.seed)).toEqual(
      Array.from({ length: 8 }, (_, index) => 200 + index),
    );
    const manifest = JSON.parse(await readFile(join(outDir, "run-manifest.json"), "utf8")) as {
      schemaVersion: number;
      groupPlanSha256: string;
    };
    expect(manifest).toMatchObject({
      schemaVersion: 4,
      groupPlanSha256: options.groupPlan?.sha256,
    });

    const tamperedRows = [...rows];
    [tamperedRows[0], tamperedRows[1]] = [tamperedRows[1]!, tamperedRows[0]!];
    await writeFile(
      join(outDir, "selected-rows.json"),
      `${JSON.stringify(tamperedRows, null, 2)}\n`,
      "utf8",
    );

    await expect(
      loadOrCreateRunState(
        options,
        flags,
        experiment,
        { health: vi.fn(async () => policyAtLaunch) } as never,
      ),
    ).rejects.toThrow("task at index 0 does not match the immutable group plan");
  });

  it("persists and validates exact group seeds in frozen run artifacts", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-run-state-test-"));
    roots.push(root);
    const rowsFile = join(root, "rows.json");
    const outDir = join(root, "run");
    await writeFile(
      rowsFile,
      JSON.stringify(
        Array.from({ length: 8 }, (_, index) => ({ instance_id: `task-${index + 1}` })),
      ),
      "utf8",
    );
    const groupSeeds = [
      42,
      43,
      20260724,
      20260725,
      20260734,
      20260735,
      20260744,
      20260745,
    ];
    const flags = parseCli([
      "run-swebench-grpo",
      "--router-id",
      "router-1",
      "--organization-id",
      "org-1",
      "--policy-endpoint",
      "https://policy.example.test",
      "--tasks",
      "8",
      "--rows-file",
      rowsFile,
      "--out-dir",
      outDir,
      "--group-seeds",
      groupSeeds.join(","),
    ]).flags;
    const options = resolveOptions(flags);
    const experiment: ProductionRoutingExperiment = {
      publicEvalCatalog: Array.from({ length: 12 }, (_, index) => catalogCard(index)),
      sourceRoutingStrategy: "dari",
      speculativeRouting: false,
      buildRoutingState: async () => {
        throw new Error("not used by run-state creation");
      },
      runRoutedInteraction: async () => {
        throw new Error("not used by run-state creation");
      },
    };
    const policyClient = {
      health: vi.fn(async () => policyAtLaunch),
    };

    const state = await loadOrCreateRunState(
      options,
      flags,
      experiment,
      policyClient as never,
    );

    expect(state.evalPermutations.map((permutation) => permutation.seed)).toEqual(groupSeeds);
    const manifest = JSON.parse(await readFile(join(outDir, "run-manifest.json"), "utf8")) as {
      schemaVersion: number;
      groupSeeds: number[];
    };
    expect(manifest).toMatchObject({ schemaVersion: 4, groupSeeds });
    const persistedPermutations = (await readFile(join(outDir, "eval-groups.jsonl"), "utf8"))
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line) as { seed: number });
    expect(persistedPermutations.map((permutation) => permutation.seed)).toEqual(groupSeeds);

    const tamperedPermutation = persistedPermutations[3];
    if (tamperedPermutation === undefined) throw new Error("missing test permutation");
    tamperedPermutation.seed += 1;
    await writeFile(
      join(outDir, "eval-groups.jsonl"),
      `${persistedPermutations.map((permutation) => JSON.stringify(permutation)).join("\n")}\n`,
      "utf8",
    );

    await expect(
      loadOrCreateRunState(options, flags, experiment, policyClient as never),
    ).rejects.toThrow("eval permutation seed at task index 3 does not match the run manifest");
  });

  it("allows only the runtime budget cap to change when resuming frozen artifacts", async () => {
    const outDir = await mkdtemp(join(tmpdir(), "grpo-run-state-resume-test-"));
    roots.push(outDir);
    const baseOptions = resumeOptions(outDir, 300);
    await writeFile(
      join(outDir, "run-manifest.json"),
      `${JSON.stringify({
        schemaVersion: 2,
        kind: "swebench_grpo_run",
        mode: "train",
        continueGrpoCheckpoint: false,
        runId: "run-1",
        routerId: "router-1",
        sourceRoutingStrategy: null,
        experimentRoutingStrategy: "dari",
        identityKind: "organization_id",
        policyEndpoint: "https://policy.example.test",
        taskCount: 1,
        trajectoryCount: 2,
        trajectoryConcurrency: 2,
        maxTurns: 40,
        budgetUsd: 300,
        budgetScope: "model_provider_cost",
        seed: 42,
        groupSeeds: [42],
        agentStepPenaltyWeight: 0.005,
        leaseTurns: [],
        decisionTurnLag: 0,
        agentStepPenaltyBasis: "extra_model_calls",
        thinkingTokenPenaltyWeight: 0,
        preferenceBonusWeight: 0,
        preferredModels: [],
        routerHistoryCharBudget: null,
        dataset: "SWE-bench/SWE-bench_Verified",
        config: "default",
        split: "test",
        policyAtLaunch,
        createdAt: "2026-07-20T00:00:00.000Z",
      }, null, 2)}\n`,
      "utf8",
    );
    await writeFile(join(outDir, "selected-rows.json"), `[{"instance_id":"task-1"}]\n`, "utf8");
    await writeFile(
      join(outDir, "eval-groups.jsonl"),
      `${JSON.stringify({
        schemaVersion: 1,
        kind: "grpo_eval_permutation",
        seed: 42,
        seeds: { count: 1, sample: 2, order: 3, jitter: 4 },
        minCardCount: 0,
        maxCardCount: 0,
        evals: [],
      })}\n`,
      "utf8",
    );

    await expect(
      loadOrCreateRunState(
        resumeOptions(outDir, 900),
        {},
        { sourceRoutingStrategy: null } as never,
        {} as never,
      ),
    ).resolves.toMatchObject({
      rows: [{ instance_id: "task-1" }],
    });

    const manifestPath = join(outDir, "run-manifest.json");
    const legacyManifest = JSON.parse(await readFile(manifestPath, "utf8")) as {
      schemaVersion: number;
    };
    legacyManifest.schemaVersion = 1;
    await writeFile(manifestPath, `${JSON.stringify(legacyManifest, null, 2)}\n`, "utf8");
    await expect(
      loadOrCreateRunState(
        resumeOptions(outDir, 900),
        {},
        { sourceRoutingStrategy: null } as never,
        {} as never,
      ),
    ).resolves.toMatchObject({
      rows: [{ instance_id: "task-1" }],
    });
    await expect(
      loadOrCreateRunState(
        { ...baseOptions, agentStepPenaltyWeight: 0 },
        {},
        { sourceRoutingStrategy: null } as never,
        {} as never,
      ),
    ).rejects.toThrow("Existing GRPO run manifest does not match requested options");
    // The pre-format manifest prompted with candidate standing, so a raw-score
    // resume would change what the policy is trained on.
    await expect(
      loadOrCreateRunState(
        { ...resumeOptions(outDir, 900), evalScoreFormat: "raw" },
        {},
        { sourceRoutingStrategy: null } as never,
        {} as never,
      ),
    ).rejects.toThrow("Existing GRPO run manifest does not match requested options");
  });

  it("freezes the eval score format in the run manifest", async () => {
    const root = await mkdtemp(join(tmpdir(), "grpo-run-state-raw-test-"));
    roots.push(root);
    const rowsFile = join(root, "rows.json");
    const outDir = join(root, "run");
    await writeFile(
      rowsFile,
      JSON.stringify(
        Array.from({ length: 8 }, (_, index) => ({ instance_id: `task-${index + 1}` })),
      ),
      "utf8",
    );
    const argv = [
      "run-swebench-grpo",
      "--router-id",
      "router-1",
      "--organization-id",
      "org-1",
      "--policy-endpoint",
      "https://policy.example.test",
      "--tasks",
      "8",
      "--rows-file",
      rowsFile,
      "--out-dir",
      outDir,
    ];
    const rawFlags = parseCli(argv).flags;
    const experiment: ProductionRoutingExperiment = {
      publicEvalCatalog: Array.from({ length: 12 }, (_, index) => catalogCard(index)),
      sourceRoutingStrategy: "dari",
      speculativeRouting: false,
      buildRoutingState: async () => {
        throw new Error("not used by run-state creation");
      },
      runRoutedInteraction: async () => {
        throw new Error("not used by run-state creation");
      },
    };
    const policyClient = { health: vi.fn(async () => policyAtLaunch) };

    await loadOrCreateRunState(resolveOptions(rawFlags), rawFlags, experiment, policyClient as never);
    const manifest = JSON.parse(await readFile(join(outDir, "run-manifest.json"), "utf8")) as {
      evalScoreFormat: string;
    };
    expect(manifest.evalScoreFormat).toBe("raw");

    // Resuming with the same format works; switching back to standing would
    // change the policy's observation mid-run.
    await expect(
      loadOrCreateRunState(resolveOptions(rawFlags), rawFlags, experiment, policyClient as never),
    ).resolves.toMatchObject({ rows: expect.arrayContaining([{ instance_id: "task-1" }]) });
    const standingFlags = parseCli([...argv, "--eval-score-format", "standing"]).flags;
    await expect(
      loadOrCreateRunState(resolveOptions(standingFlags), standingFlags, experiment, policyClient as never),
    ).rejects.toThrow("Existing GRPO run manifest does not match requested options");
  });
});

function resumeOptions(outDir: string, budgetUsd: number): RunGrpoOptions {
  return {
    mode: "train",
    continueGrpoCheckpoint: false,
    routerId: "router-1",
    organizationId: "org-1",
    frozenResolvePath: undefined,
    frozenResolveSha256: undefined,
    policyEndpoint: "https://policy.example.test",
    policyBearerToken: undefined,
    policyTimeoutMs: 60_000,
    runId: "run-1",
    outDir,
    groupPlan: undefined,
    taskCount: 1,
    harborTaskCount: 0,
    harborDataset: "dari-ai/nextjs-selfbench",
    totalTaskCount: 1,
    evalPool: undefined,
    evalCatalog: undefined,
    candidateSets: undefined,
    setsPerTask: 1,
    trajectoryCount: 2,
    trajectoryConcurrency: 2,
    maxTurns: 40,
    budgetUsd,
    stopAfterTaskCount: undefined,
    seed: 42,
    groupSeeds: [42],
    agentStepPenaltyWeight: 0.005,
    leaseTurns: [],
    decisionTurnLag: 0,
    evalScoreFormat: "standing",
    thinkingTokenPenaltyWeight: 0,
    preferenceBonusWeight: 0,
    preferredModels: [],
    routerHistoryCharBudget: undefined,
    verbose: false,
  };
}

describe("expandRowsAcrossCandidateSets", () => {
  const sets = ["setA", "setB", "setC", "setD"].map((key) => ({ key, path: `${key}.json`, sha256: "x" }));
  const baseRows = Array.from({ length: 5 }, (_, index) => ({ instance_id: `task-${index}` }));

  it("expands epoch-major with distinct sets per task, deterministically", () => {
    const options = { candidateSets: sets, setsPerTask: 2, seed: 42 };
    const rows = expandRowsAcrossCandidateSets(baseRows, options);
    const repeated = expandRowsAcrossCandidateSets(baseRows, options);
    expect(rows).toEqual(repeated);
    expect(rows).toHaveLength(10);
    // Epoch 1 covers every task once before any repeats.
    expect(rows.slice(0, 5).map((row) => row["instance_id"])).toEqual(
      baseRows.map((row) => row.instance_id),
    );
    for (let index = 0; index < 5; index += 1) {
      const first = rows[index]!["_candidate_set"];
      const second = rows[index + 5]!["_candidate_set"];
      expect(rows[index]!["instance_id"]).toBe(rows[index + 5]!["instance_id"]);
      expect(first).not.toBe(second);
      expect(sets.map((set) => set.key)).toContain(first);
    }
    // Task keys are set-suffixed and unique across the run.
    const keys = rows.map((row) => rowTaskKey(row));
    expect(new Set(keys).size).toBe(10);
    expect(keys[0]).toBe(`task-0--${String(rows[0]!["_candidate_set"])}`);
  });

  it("passes rows through untouched without candidate sets", () => {
    const rows = expandRowsAcrossCandidateSets(baseRows, {
      candidateSets: undefined,
      setsPerTask: 1,
      seed: 42,
    });
    expect(rows).toEqual(baseRows);
    expect(rowTaskKey(rows[0]!)).toBe("task-0");
  });
});
