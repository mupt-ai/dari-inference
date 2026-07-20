import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

import type { GrpoPolicyHealth } from "../../orchestration/policyProtocol.js";
import type { ProductionRoutingExperiment } from "../../routing/productionRouting.js";
import type { JsonObject } from "../../types.js";
import { parseCli } from "../args.js";
import { resolveOptions } from "./run-options.js";
import { loadOrCreateRunState } from "./run-state.js";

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
      sourceRoutingStrategy: "slm",
      speculativeRouting: false,
      buildRoutingState: async () => {
        throw new Error("not used by run-state creation");
      },
      runRoutedChatCompletion: async () => {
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
    expect(manifest).toMatchObject({ schemaVersion: 2, groupSeeds });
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
});
